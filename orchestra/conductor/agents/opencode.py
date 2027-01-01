"""Run a job with `opencode run` (OpenCode 2)."""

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

_DENIED = (("shell", "canon *"), ("shell", "orchestra *"))
_DENIED_WHEN_READ_ONLY = (("edit", "*"),)


def _permissions(job: AgentJob) -> str:
    denied = _DENIED + (_DENIED_WHEN_READ_ONLY if job.tools == "read-only" else ())
    rules = [
        {"action": action, "resource": resource, "effect": "deny"} for action, resource in denied
    ]
    return json.dumps({"permissions": rules})


def _xdg(env: Mapping[str, str], variable: str, fallback: str) -> Path:
    return Path(env[variable]) if env.get(variable) else Path.home() / fallback


class _OpenCode(CliTool):
    executable: ClassVar[str] = "opencode"


class OpenCodeAdapter(CliAdapter):
    name: ClassVar[str] = "opencode"
    cli: ClassVar[type[CliTool]] = _OpenCode

    def discover(self, cwd: Path) -> ProviderDiscovery:
        missing = self.missing_executable()
        if missing is not None:
            return missing
        sign_in, sign_in_reason = self._sign_in(cwd)
        return ProviderDiscovery(
            installed=True,
            sign_in=sign_in,
            login_instruction="opencode auth login",
            models=self._models(cwd),
            sign_in_reason=sign_in_reason,
        )

    def _sign_in(self, cwd: Path) -> tuple[SignInState, str | None]:
        args = ["auth", "list", "--format", "json", "--standalone"]
        attempt = self.run_discovery(cwd, args)
        reason = self.discovery_failure_reason(args, attempt)
        if reason is not None:
            return "unavailable", reason
        parsed = read_json(attempt.stdout)
        if not is_array(parsed):
            return (
                "unavailable",
                "opencode auth list --format json --standalone printed unparseable output",
            )
        if parsed:
            return "signed-in", None
        return "signed-out", None

    def _models(self, cwd: Path) -> ModelCatalog:
        args = ["models", "--standalone"]
        attempt = self.run_discovery(cwd, args)
        reason = self.discovery_failure_reason(args, attempt)
        if reason is not None:
            return ModelCatalog.unavailable(reason)
        return listed_model_catalog(attempt.stdout, "opencode models --standalone")

    def arguments(self, job: AgentJob, prompt: str) -> list[str]:
        # The shared background service would run tools outside this job's env and sandbox.
        args = ["run", "--standalone", "--format", "json", "--auto"]
        if job.model:
            args += ["--model", job.model]
        return args

    def environment(self, job: AgentJob) -> Mapping[str, str]:
        return {**super().environment(job), "OPENCODE_CONFIG_CONTENT": _permissions(job)}

    @contextmanager
    def sandbox_context(
        self, job: AgentJob, scratch: Path, env: Mapping[str, str]
    ) -> Generator[tuple[Sequence[Path], Mapping[str, str]]]:
        directories = (
            _xdg(env, "XDG_DATA_HOME", ".local/share") / "opencode",
            _xdg(env, "XDG_STATE_HOME", ".local/state") / "opencode",
            _xdg(env, "XDG_CONFIG_HOME", ".config") / "opencode",
        )
        yield tuple(path for path in directories if path.exists()), {}

    def read(self, stdout: str, job: AgentJob) -> Reply | None:
        events = json_events(stdout)
        texts: dict[str, list[str]] = {}
        error: str | None = None
        completed = False
        tokens: int | None = None
        cost: float | None = None
        for event in events:
            kind = event.get("type")
            part = event.get("part")
            if kind == "error":
                failure = event.get("error")
                message = failure.get("message") if is_object(failure) else None
                error = message if isinstance(message, str) else ""
            if not is_object(part):
                continue
            if kind == "text":
                message_id, text = part.get("messageID"), part.get("text")
                if isinstance(message_id, str) and isinstance(text, str):
                    texts.setdefault(message_id, []).append(text)
            elif kind == "step_finish":
                completed = part.get("reason") == "stop"
                if completed:
                    error = None
                used = _tokens(part.get("tokens"))
                if used is not None:
                    tokens = (tokens or 0) + used
                price = part.get("cost")
                if isinstance(price, (int, float)):
                    cost = (cost or 0.0) + price
        paths = _opened_paths(events)
        if error is not None:
            return Reply(error, True, tokens, cost, paths)
        if completed and texts:
            return Reply("".join(list(texts.values())[-1]), False, tokens, cost, paths)
        return None


def _tokens(usage: object) -> int | None:
    if not is_object(usage):
        return None
    cache = usage.get("cache")
    values = [usage.get(name) for name in ("input", "output", "reasoning")]
    if is_object(cache):
        values += [cache.get("read"), cache.get("write")]
    counts = [value for value in values if type(value) is int]
    return sum(counts) if counts else None


def _opened_paths(events: Sequence[dict[str, object]]) -> tuple[str, ...]:
    found: list[str] = []
    for event in events:
        part = event.get("part")
        if event.get("type") != "tool_use" or not is_object(part) or part.get("tool") != "read":
            continue
        state = part.get("state")
        if not is_object(state) or state.get("status") != "completed":
            continue
        fields = state.get("input")
        path = fields.get("path") if is_object(fields) else None
        if isinstance(path, str) and path and path not in found:
            found.append(path)
    return tuple(found)
