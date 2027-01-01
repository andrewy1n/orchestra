"""Run a job with `agy`, the Antigravity CLI."""

from __future__ import annotations

import json
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import ClassVar

from orchestra.conductor.agents.base import (
    CliAdapter,
    Reply,
    is_array,
    is_object,
    json_events,
    listed_model_catalog,
)
from orchestra.conductor.agents.types import AgentJob
from orchestra.config.providers import ModelCatalog, ProviderDiscovery, SignInState
from orchestra.tools.cli_tool import CliTool, read_json

_DENIED = ("command(canon)", "command(orchestra)")
_DENIED_WHEN_READ_ONLY = ("write_file(*)",)


def _user_denied() -> tuple[str, ...]:
    # `--settings` replaces the user's `permissions`, so their deny rules are repeated in it.
    settings = Path.home() / ".gemini" / "antigravity-cli" / "settings.json"
    if not settings.is_file():
        return ()
    value = read_json(settings.read_text(encoding="utf-8"))
    if not is_object(value):
        raise ValueError(f"cannot read Antigravity settings: {settings}")
    if "permissions" not in value:
        return ()
    permissions = value["permissions"]
    if not is_object(permissions):
        raise ValueError(f"`permissions` is not an object in Antigravity settings: {settings}")
    if "deny" not in permissions:
        return ()
    denied = permissions["deny"]
    if not is_array(denied):
        raise ValueError(f"`permissions.deny` is not a list in Antigravity settings: {settings}")
    rules = tuple(rule for rule in denied if isinstance(rule, str))
    if len(rules) != len(denied):
        raise ValueError(
            f"`permissions.deny` has a non-string rule in Antigravity settings: {settings}"
        )
    return rules


class _Antigravity(CliTool):
    executable: ClassVar[str] = "agy"


class AntigravityAdapter(CliAdapter):
    name: ClassVar[str] = "antigravity"
    cli: ClassVar[type[CliTool]] = _Antigravity

    def discover(self, cwd: Path) -> ProviderDiscovery:
        missing = self.missing_executable()
        if missing is not None:
            return missing
        sign_in, sign_in_reason = self._sign_in(cwd)
        return ProviderDiscovery(
            installed=True,
            sign_in=sign_in,
            login_instruction="agy login",
            models=self._models(cwd),
            sign_in_reason=sign_in_reason,
        )

    def _sign_in(self, cwd: Path) -> tuple[SignInState, str | None]:
        args = ["login", "--status"]
        attempt = self.run_discovery(cwd, args)
        if attempt.timed_out or attempt.returncode is None:
            reason = self.discovery_failure_reason(args, attempt)
            return "unavailable", reason or "agy login --status failed"
        if attempt.returncode == 0:
            return "signed-in", None
        if attempt.returncode == 1:
            return "signed-out", None
        reason = self.discovery_failure_reason(args, attempt)
        return "unavailable", reason or f"agy exited with code {attempt.returncode}"

    def _models(self, cwd: Path) -> ModelCatalog:
        args = ["models"]
        attempt = self.run_discovery(cwd, args)
        reason = self.discovery_failure_reason(args, attempt)
        if reason is not None:
            return ModelCatalog.unavailable(reason)
        return listed_model_catalog(attempt.stdout, "agy models")

    def arguments(self, job: AgentJob, prompt: str) -> list[str]:
        denied = _user_denied() + _DENIED
        if job.tools == "read-only":
            denied += _DENIED_WHEN_READ_ONLY
        # A shared server would run tools outside this job's env and sandbox.
        args = [
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--no-server",
            "--dangerously-skip-permissions",
            "--settings",
            json.dumps({"permissions": {"deny": list(denied)}}),
        ]
        if job.model:
            args += ["--model", job.model]
        for directory in job.extra_dirs:
            args += ["--add-dir", str(directory)]
        return args

    def stdin(self, prompt: str) -> str:
        return json.dumps({"event": "user", "message": {"content": prompt}}) + "\n"

    @contextmanager
    def sandbox_context(
        self, job: AgentJob, scratch: Path, env: Mapping[str, str]
    ) -> Generator[tuple[Sequence[Path], Mapping[str, str]]]:
        config_dir = Path.home() / ".gemini"
        yield (config_dir,) if config_dir.exists() else (), {}

    def read(self, stdout: str, job: AgentJob) -> Reply | None:
        steps: list[dict[str, object]] = []
        result: dict[str, object] | None = None
        for event in json_events(stdout):
            step, final = event.get("step_update"), event.get("result")
            if is_object(step):
                steps.append(step)
            if event.get("event") == "result" and is_object(final):
                result = final
        if result is None:
            return None
        usage = result.get("usage")
        total = usage.get("total_tokens") if is_object(usage) else None
        tokens = total if type(total) is int else None
        paths = _opened_paths(steps)
        if result.get("status") != "SUCCESS":
            error = result.get("error")
            reason = error if isinstance(error, str) else str(result.get("status", ""))
            return Reply(reason, True, tokens, opened_paths=paths)
        text = _final_text(steps)
        return Reply(text, False, tokens, opened_paths=paths) if text else None


def _final_text(steps: Sequence[dict[str, object]]) -> str:
    # `result.response` also holds the messages written before each tool call.
    parts: list[str] = []
    for step in steps:
        if step.get("step_type") == "tool":
            parts.clear()
        elif step.get("step_type") == "agent_response":
            delta = step.get("text_delta")
            if isinstance(delta, str):
                parts.append(delta)
    return "".join(parts).strip()


def _opened_paths(steps: Sequence[dict[str, object]]) -> tuple[str, ...]:
    found: list[str] = []
    for step in steps:
        if step.get("tool_name") != "read_file" or step.get("state") != "DONE":
            continue
        info = step.get("tool_info")
        parameters = info.get("parameters") if is_object(info) else None
        path = parameters.get("Path") if is_object(parameters) else None
        if isinstance(path, str) and path and path not in found:
            found.append(path)
    return tuple(found)
