"""Run one agent job and report what it said and cost."""

from __future__ import annotations

import json
import os
import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar, Literal, Protocol, TypeGuard

from orchestra.stage.hooks import JOB_ENV
from orchestra.tools.cli_tool import CliTool, RunTimeout
from orchestra.tools.errors import ToolNotFoundError

JobRole = Literal["build", "batch", "fix", "resolve", "repair", "review", "outcome"]
READ_ONLY_ROLES: tuple[JobRole, ...] = ("review", "outcome")

_EDIT_TOOLS = "Read,Edit,Write,Glob,Grep,Bash"
_READ_TOOLS = "Read,Glob,Grep,Bash"
_DENIED = ("Bash(canon *)", "Bash(orchestra *)")
_DENIED_WHEN_READ_ONLY = ("Edit", "Write", "NotebookEdit")
_TOKEN_FIELDS = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "output_tokens",
)


class JobFailed(RuntimeError):
    """The runner could not finish a job; a later run may."""


@dataclass(frozen=True)
class AgentJob:
    role: JobRole
    prompt_file: Path
    cwd: Path
    timeout_s: int
    extra_dirs: tuple[Path, ...] = ()


@dataclass(frozen=True)
class JobResult:
    final_text: str
    is_error: bool
    tokens_total: int | None = None
    cost_usd: float | None = None
    duration_s: float = 0.0


class JobRunner(Protocol):
    def run(self, job: AgentJob) -> JobResult: ...


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def _is_array(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _result_object(output: str) -> dict[str, object] | None:
    try:
        value: object = json.loads(output)
    except json.JSONDecodeError:
        return None
    entries = value if _is_array(value) else [value]
    for entry in reversed(entries):
        if _is_object(entry) and entry.get("type") == "result":
            return entry
    return None


def _tokens(usage: object) -> int | None:
    if not _is_object(usage):
        return None
    counts = [value for name in _TOKEN_FIELDS if type(value := usage.get(name)) is int]
    return sum(counts) if counts else None


class _Claude(CliTool):
    executable: ClassVar[str] = "claude"

    def invoke(self, args: Sequence[str], prompt: str) -> tuple[int, str, str]:
        argv = [self.executable, *args]
        try:
            done = self._run(
                argv,
                cwd=self._cwd,
                input=prompt,
                timeout=self._timeout,
                capture_output=True,
                text=True,
                check=False,
                env=self._env,
            )
        except OSError as error:
            raise ToolNotFoundError(f"cannot run {argv[0]}: {error}", argv, None, "") from error
        return done.returncode, done.stdout, done.stderr


def _args(job: AgentJob, model: str | None) -> list[str]:
    read_only = job.role in READ_ONLY_ROLES
    args = ["-p", "--output-format", "json", "--strict-mcp-config"]
    if model:
        args += ["--model", model]
    if job.extra_dirs:
        args += ["--add-dir", *map(str, job.extra_dirs)]
    args += ["--allowedTools", _READ_TOOLS if read_only else _EDIT_TOOLS]
    args += ["--disallowedTools", *_DENIED]
    if read_only:
        args += _DENIED_WHEN_READ_ONLY
    return args


@dataclass(frozen=True)
class ClaudeCliRunner:
    model: str | None = None

    def run(self, job: AgentJob) -> JobResult:
        env = {**os.environ, JOB_ENV: "1"}
        env.pop("CLAUDECODE", None)
        claude = _Claude(job.cwd, timeout=job.timeout_s, env=env)
        prompt = job.prompt_file.read_text(encoding="utf-8")
        started = time.monotonic()
        try:
            code, stdout, stderr = claude.invoke(_args(job, self.model), prompt)
        except RunTimeout:
            return JobResult(
                f"claude timed out after {job.timeout_s}s",
                True,
                duration_s=time.monotonic() - started,
            )
        duration = time.monotonic() - started
        found = _result_object(stdout)
        if found is None:
            detail = (stderr or stdout).strip()[-2000:]
            return JobResult(
                f"claude exited with code {code} and no result: {detail}",
                True,
                duration_s=duration,
            )
        text = found.get("result")
        cost = found.get("total_cost_usd")
        return JobResult(
            text if isinstance(text, str) else str(found.get("subtype", "")),
            found.get("is_error") is not False or code != 0,
            _tokens(found.get("usage")),
            float(cost) if isinstance(cost, (int, float)) else None,
            duration,
        )
