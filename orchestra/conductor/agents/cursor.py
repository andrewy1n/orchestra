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
    without_events,
)
from orchestra.conductor.agents.types import AgentJob
from orchestra.tools.cli_tool import CliTool

_PROMPT_LIMIT = 100_000


class _Cursor(CliTool):
    executable: ClassVar[str] = "cursor-agent"


class CursorAdapter(CliAdapter):
    name: ClassVar[str] = "cursor"
    cli: ClassVar[type[CliTool]] = _Cursor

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
            elif job.role == "review":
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
