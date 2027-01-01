"""Run a job with `cursor-agent -p`."""

from __future__ import annotations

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
    without_events,
)
from orchestra.conductor.agents.types import AgentJob
from orchestra.config.providers import ModelCatalog, ProviderDiscovery, SignInState
from orchestra.tools.cli_tool import CliTool, read_json

_PROMPT_LIMIT = 100_000


class _Cursor(CliTool):
    executable: ClassVar[str] = "cursor-agent"


class CursorAdapter(CliAdapter):
    name: ClassVar[str] = "cursor"
    cli: ClassVar[type[CliTool]] = _Cursor

    def discover(self, cwd: Path) -> ProviderDiscovery:
        missing = self.missing_executable()
        if missing is not None:
            return missing
        sign_in, sign_in_reason = self._sign_in(cwd)
        return ProviderDiscovery(
            installed=True,
            sign_in=sign_in,
            login_instruction="cursor-agent login",
            models=self._models(cwd),
            sign_in_reason=sign_in_reason,
        )

    def _sign_in(self, cwd: Path) -> tuple[SignInState, str | None]:
        args = ["status", "--format", "json"]
        attempt = self.run_discovery(cwd, args)
        reason = self.discovery_failure_reason(args, attempt)
        if reason is not None:
            return "unavailable", reason
        parsed = read_json(attempt.stdout)
        authenticated = parsed.get("isAuthenticated") if is_object(parsed) else None
        if type(authenticated) is not bool:
            return "unavailable", "cursor-agent status --format json printed unparseable output"
        if authenticated:
            return "signed-in", None
        return "signed-out", None

    def _models(self, cwd: Path) -> ModelCatalog:
        args = ["models"]
        attempt = self.run_discovery(cwd, args)
        reason = self.discovery_failure_reason(args, attempt)
        if reason is not None:
            return ModelCatalog.unavailable(reason)
        return listed_model_catalog(
            attempt.stdout,
            "cursor-agent models",
            cursor=True,
            strip_zero_width=True,
        )

    def arguments(self, job: AgentJob, prompt: str) -> list[str]:
        args = ["-p", "--output-format", "stream-json", "--trust"]
        if job.model:
            args += ["--model", job.model]
        directories = list(job.extra_dirs)
        if len(prompt.encode("utf-8")) > _PROMPT_LIMIT:
            directories.append(job.prompt_file.parent)
            prompt = f"Read the file {job.prompt_file} and follow the instructions in it."
        for directory in directories:
            args += ["--add-dir", str(directory)]
        if job.sandbox:
            args += ["--sandbox", "disabled"]
        args += ["--mode", "ask"] if job.tools == "read-only" else ["--force"]
        return [*args, "--", prompt]

    @contextmanager
    def sandbox_context(
        self, job: AgentJob, scratch: Path, env: Mapping[str, str]
    ) -> Generator[tuple[Sequence[Path], Mapping[str, str]]]:
        home = Path.home()
        config_home = (
            Path(env["XDG_CONFIG_HOME"]) if env.get("XDG_CONFIG_HOME") else home / ".config"
        )
        existing = tuple(
            path for path in (home / ".cursor", config_home / "cursor") if path.exists()
        )
        yield existing, {}

    def stdin(self, prompt: str) -> str:
        return ""

    def diagnostic(self, stdout: str, job: AgentJob) -> str:
        return stdout if job.role == "review" else without_events(stdout)

    def read(self, stdout: str, job: AgentJob) -> Reply | None:
        events = json_events(stdout)
        for entry in reversed(events):
            if entry.get("type") != "result":
                continue
            text = entry.get("result")
            if not isinstance(text, str):
                text = str(entry.get("subtype", ""))
            elif job.role in ("review", "plan"):
                text = _cursor_text(events, text)
            return Reply(
                text,
                entry.get("is_error") is not False,
                opened_paths=_cursor_opened_paths(events),
            )
        return None


def _cursor_text(events: Sequence[dict[str, object]], text: str) -> str:
    # Cursor joins every assistant message into `result` without a separator.
    messages: list[str] = []
    final = 0
    for event in events:
        if event.get("type") == "tool_call":
            final = len(messages)
        if event.get("type") != "assistant":
            continue
        message = event.get("message")
        content = message.get("content") if is_object(message) else None
        if not is_array(content):
            continue
        parts = [
            part
            for block in content
            if is_object(block) and isinstance(part := block.get("text"), str)
        ]
        messages.append("".join(parts))
    answer = "".join(messages[final:])
    if final and answer and "".join(messages) == text:
        return answer
    return text


def _cursor_opened_paths(events: Sequence[dict[str, object]]) -> tuple[str, ...]:
    found: list[str] = []
    for event in events:
        if event.get("type") != "tool_call" or event.get("subtype") != "completed":
            continue
        tool_call = event.get("tool_call")
        read = tool_call.get("readToolCall") if is_object(tool_call) else None
        if not is_object(read):
            continue
        result = read.get("result")
        if not is_object(result) or "success" not in result:
            continue
        args = read.get("args")
        path = args.get("path") if is_object(args) else None
        if isinstance(path, str) and path and path not in found:
            found.append(path)
    return tuple(found)
