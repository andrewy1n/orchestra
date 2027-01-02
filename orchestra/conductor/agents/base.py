"""What every adapter that runs an agent CLI shares."""

from __future__ import annotations

import os
import re
import shutil
import tempfile
import time
from abc import ABC, abstractmethod
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import ClassVar, TypeGuard

from orchestra.canon.job import JOB_ENV
from orchestra.conductor.agents.errors import classify
from orchestra.conductor.agents.types import AgentJob, AgentResult, ErrorKind, Status
from orchestra.config.providers import DISCOVERY_TIMEOUT_S, ModelCatalog, ProviderDiscovery
from orchestra.tools.cli_tool import Attempt, CliTool, read_json
from orchestra.tools.queue_wait import WAIT_DIR, anyone_waits, create_lanes
from orchestra.tools.sandbox import SandboxPolicy, attempt_sandboxed

_DETAIL_LIMIT = 2000
_CURSOR_NOTICE = re.compile(r"Available models|Tip: .*")
_MODEL_ID = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._/@:+-]*[A-Za-z0-9])?$")
_DIAGNOSTIC_PREFIXES = (
    "error",
    "fatal",
    "failed",
    "failure",
    "usage",
    "warning",
    "no models",
    "not logged in",
    "unable",
    "cannot",
)
_ZERO_WIDTH = str.maketrans("", "", "\u200b\u200c\u200d\u2060\ufeff")


def is_object(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def is_array(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def json_events(stdout: str) -> list[dict[str, object]]:
    """JSON objects from a single value, a list, or newline-delimited stream output."""
    value = read_json(stdout)
    if is_object(value):
        return [value]
    if is_array(value):
        return [entry for entry in value if is_object(entry)]
    events: list[dict[str, object]] = []
    for line in stdout.split("\n"):
        parsed = read_json(line)
        if is_object(parsed):
            events.append(parsed)
    return events


def without_events(stdout: str) -> str:
    """Drop stream events, whose tool output can quote the message of any fault."""
    kept: list[str] = []
    for line in stdout.split("\n"):
        value = read_json(line)
        if not (is_object(value) and "type" in value):
            kept.append(line)
    return "\n".join(kept)


def _default_cache_paths(env: Mapping[str, str]) -> list[Path]:
    cache_home = (
        Path(env["XDG_CACHE_HOME"]) if env.get("XDG_CACHE_HOME") else Path.home() / ".cache"
    )
    data_home = (
        Path(env["XDG_DATA_HOME"]) if env.get("XDG_DATA_HOME") else Path.home() / ".local" / "share"
    )
    uv_data = data_home / "uv"
    cache_home.mkdir(parents=True, exist_ok=True)
    uv_data.mkdir(parents=True, exist_ok=True)
    return [cache_home, uv_data]


@dataclass(frozen=True)
class Reply:
    """What the CLI output says about the job."""

    final_text: str
    failed: bool
    tokens_total: int | None = None
    cost_usd: float | None = None
    opened_paths: tuple[str, ...] = ()


def listed_model_catalog(
    stdout: str,
    command: str,
    *,
    cursor: bool = False,
    strip_zero_width: bool = False,
) -> ModelCatalog:
    """Parse one model id from each non-empty stdout line."""
    models: list[str] = []
    seen: set[str] = set()
    for raw in stdout.splitlines():
        line = raw.translate(_ZERO_WIDTH) if strip_zero_width else raw
        stripped = line.strip()
        if not stripped or (cursor and _CURSOR_NOTICE.fullmatch(stripped)):
            continue
        model_id = _listed_model_id(line, cursor=cursor)
        lowered = stripped.lower()
        if (
            model_id is None
            or not _MODEL_ID.fullmatch(model_id)
            or any(lowered.startswith(prefix) for prefix in _DIAGNOSTIC_PREFIXES)
        ):
            return ModelCatalog.unavailable(f"{command} printed an unparseable line: {stripped}")
        if model_id not in seen:
            seen.add(model_id)
            models.append(model_id)
    return ModelCatalog.available(tuple(models))


def _listed_model_id(line: str, *, cursor: bool) -> str | None:
    stripped = line.strip()
    if cursor and (" - " in line or stripped.endswith(" -") or stripped.startswith("- ")):
        if " - " in line:
            left, _, right = line.partition(" - ")
        elif stripped.endswith(" -"):
            left, right = stripped[: -len(" -")], ""
        else:
            left, right = "", stripped[len("- ") :]
        if not left.strip() or not right.strip():
            return None
        return left.strip()
    parts = stripped.split()
    return parts[0] if parts else None


class CliAdapter(ABC):
    name: ClassVar[str]
    cli: ClassVar[type[CliTool]]
    discovery_timeout_s: ClassVar[float] = DISCOVERY_TIMEOUT_S

    @abstractmethod
    def arguments(self, job: AgentJob, prompt: str) -> list[str]: ...

    @abstractmethod
    def read(self, stdout: str, job: AgentJob) -> Reply | None:
        """Return None when the output holds no readable result."""

    def discover(self, cwd: Path) -> ProviderDiscovery:
        del cwd
        missing = self.missing_executable()
        if missing is not None:
            return missing
        executable = self.cli.executable
        return ProviderDiscovery(
            installed=True,
            sign_in="unavailable",
            login_instruction=None,
            models=ModelCatalog.unavailable("model discovery is not supported"),
            sign_in_reason=f"{executable} does not support sign-in discovery",
        )

    def missing_executable(self) -> ProviderDiscovery | None:
        executable = self.cli.executable
        if shutil.which(executable) is not None:
            return None
        reason = f"{executable} is not installed"
        return ProviderDiscovery(
            installed=False,
            sign_in="unavailable",
            login_instruction=None,
            models=ModelCatalog.unavailable(reason),
            sign_in_reason=reason,
        )

    def run_discovery(self, cwd: Path, args: Sequence[str]) -> Attempt:
        return self.cli(cwd, timeout=self.discovery_timeout_s).attempt(list(args), None)

    def discovery_failure_reason(self, args: Sequence[str], attempt: Attempt) -> str | None:
        executable = self.cli.executable
        command = " ".join((executable, *args))
        if attempt.timed_out:
            return f"{executable} timed out after {self.discovery_timeout_s}s"
        if attempt.returncode is None:
            stderr = attempt.stderr.strip()
            return f"{command} failed: {stderr}" if stderr else f"{command} failed"
        if attempt.returncode != 0:
            stderr = attempt.stderr.strip()
            if stderr:
                return f"{executable} exited with code {attempt.returncode}: {stderr}"
            return f"{executable} exited with code {attempt.returncode}"
        return None

    def environment(self, job: AgentJob) -> Mapping[str, str]:
        del job
        return {**os.environ, JOB_ENV: "1"}

    def stdin(self, prompt: str) -> str:
        return prompt

    def diagnostic(self, stdout: str, job: AgentJob) -> str:
        """Return the output that can name the fault of a run without a result."""
        del job
        return stdout

    @contextmanager
    def sandbox_context(
        self, job: AgentJob, scratch: Path, env: Mapping[str, str]
    ) -> Generator[tuple[Sequence[Path], Mapping[str, str]]]:
        """Yield adapter-specific writable paths and env overrides inside the sandbox."""
        yield (), {}

    def _run_attempt(
        self, job: AgentJob, args: Sequence[str], stdin_text: str, env: Mapping[str, str]
    ) -> Attempt:
        if not job.sandbox:
            with tempfile.TemporaryDirectory(
                prefix="orchestra-wait-", ignore_cleanup_errors=True
            ) as wait_dir:
                cli = self.cli(job.cwd, timeout=job.timeout_s, env={**env, WAIT_DIR: wait_dir})
                return cli.attempt_tree(
                    args,
                    stdin_text,
                    job.launch,
                    output=job.transcript_file,
                    paused=partial(anyone_waits, Path(wait_dir)),
                )
        executable = shutil.which(self.cli.executable, path=env.get("PATH"))
        if executable is None:
            return Attempt(
                None,
                stderr=f"cannot run {self.cli.executable}: No such file or directory",
            )
        with tempfile.TemporaryDirectory(
            prefix="orchestra-sandbox-", ignore_cleanup_errors=True
        ) as scratch_dir:
            scratch = Path(scratch_dir)
            job_tmp = scratch / "tmp"
            job_tmp.mkdir()
            wait_dir = scratch / "wait"
            wait_dir.mkdir()
            create_lanes(env)
            with self.sandbox_context(job, scratch, env) as (adapter_paths, adapter_env):
                writable: list[Path] = []
                if job.tools == "edit":
                    writable.extend((job.cwd, *job.extra_dirs))
                writable.append(scratch)
                writable.extend(_default_cache_paths(env))
                writable.extend(adapter_paths)
                writable.extend(path.expanduser() for path in job.sandbox_writable_paths)
                sandbox_env = {
                    "GIT_OPTIONAL_LOCKS": "0",
                    "TMPDIR": str(job_tmp),
                    "TEMP": str(job_tmp),
                    "TMP": str(job_tmp),
                    WAIT_DIR: str(wait_dir),
                    "SEMGREP_LOG_FILE": str(job_tmp / "semgrep.log"),
                    "SEMGREP_SETTINGS_FILE": str(job_tmp / "semgrep_settings.yml"),
                    **adapter_env,
                }
                policy = SandboxPolicy(tuple(writable), sandbox_env)
                return attempt_sandboxed(
                    [executable, *args],
                    policy,
                    cwd=job.cwd,
                    input=stdin_text,
                    timeout=job.timeout_s,
                    env=env,
                    launch=job.launch,
                    output=job.transcript_file,
                    paused=partial(anyone_waits, wait_dir),
                )

    def run(self, job: AgentJob) -> AgentResult:
        env = {**self.environment(job), **job.extra_env}
        prompt = job.prompt_file.read_text(encoding="utf-8")
        started = time.monotonic()
        done = self._run_attempt(job, self.arguments(job, prompt), self.stdin(prompt), env)
        code, stdout, stderr = done.returncode, done.stdout, done.stderr
        executable = self.cli.executable
        if done.timed_out:
            self._keep(job, stdout, stderr)
            message = f"{executable} timed out after {job.timeout_s}s"
            if done.waited:
                message += f" plus {done.waited:.1f}s of credited queue wait"
            reply = Reply(message, True)
            return self._result(job, started, "timeout", "crash", reply)
        if code is None:
            return self._result(job, started, "error", "crash", Reply(stderr, True))
        self._keep(job, stdout, stderr)
        reply = self.read(stdout, job)
        if reply is not None and reply.failed:
            kind = classify(reply.final_text, "none")
            return self._result(job, started, "error", kind, reply)
        if reply is not None and code == 0:
            return self._result(job, started, "ok", "none", reply)
        detail = (stderr or self.diagnostic(stdout, job)).strip()[-_DETAIL_LIMIT:]
        message = f"{executable} exited with code {code} and no result: {detail}"
        if reply is not None:
            message = f"{executable} exited with code {code}: {detail}"
        kind = classify(detail, "output" if code == 0 else "crash")
        failed = Reply(
            message,
            True,
            reply.tokens_total if reply else None,
            reply.cost_usd if reply else None,
        )
        return self._result(job, started, "error", kind, failed)

    def _keep(self, job: AgentJob, stdout: str, stderr: str) -> None:
        job.transcript_file.write_text(stdout + stderr, encoding="utf-8")

    def _result(
        self,
        job: AgentJob,
        started: float,
        status: Status,
        error_kind: ErrorKind,
        reply: Reply,
    ) -> AgentResult:
        return AgentResult(
            status=status,
            error_kind=error_kind,
            final_text=reply.final_text,
            runner=self.name,
            model=job.model,
            tokens_total=reply.tokens_total,
            cost_usd=reply.cost_usd,
            duration_s=time.monotonic() - started,
            transcript=job.transcript_file if job.transcript_file.is_file() else None,
            opened_paths=list(reply.opened_paths),
        )
