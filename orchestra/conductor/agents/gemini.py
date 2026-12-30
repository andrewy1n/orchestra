"""Run a job with `gemini`."""

from __future__ import annotations

from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import ClassVar

from orchestra.conductor.agents.base import CliAdapter, Reply, is_object, json_events
from orchestra.conductor.agents.types import AgentJob
from orchestra.tools.cli_tool import CliTool

_POLICIES = Path(__file__).parent / "policies"


class _Gemini(CliTool):
    executable: ClassVar[str] = "gemini"


class GeminiAdapter(CliAdapter):
    name: ClassVar[str] = "gemini"
    cli: ClassVar[type[CliTool]] = _Gemini

    def arguments(self, job: AgentJob, prompt: str) -> list[str]:
        policy = "gemini-read-only.toml" if job.tools == "read-only" else "gemini-edit.toml"
        args = [
            "--output-format",
            "stream-json",
            "--skip-trust",
            "--approval-mode",
            "yolo",
            "--policy",
            str(_POLICIES / policy),
            "--extensions",
            "none",
            "--allowed-mcp-server-names",
            "none",
        ]
        if job.model:
            args += ["--model", job.model]
        for directory in job.extra_dirs:
            args += ["--include-directories", str(directory)]
        return args

    def environment(self, job: AgentJob) -> Mapping[str, str]:
        # Without this, a logged-out CLI asks for consent and reads the prompt as the answer.
        return {**super().environment(job), "NO_BROWSER": "true"}

    @contextmanager
    def sandbox_context(
        self, job: AgentJob, scratch: Path, env: Mapping[str, str]
    ) -> Generator[tuple[Sequence[Path], Mapping[str, str]]]:
        home = Path(env["GEMINI_CLI_HOME"]) if env.get("GEMINI_CLI_HOME") else Path.home()
        config_dir = home / ".gemini"
        yield (config_dir,) if config_dir.exists() else (), {}

    def read(self, stdout: str, job: AgentJob) -> Reply | None:
        events = json_events(stdout)
        messages: list[str] = []
        error = ""
        for event in events:
            kind = event.get("type")
            if kind in ("tool_use", "tool_result"):
                messages.clear()
            elif kind == "message" and event.get("role") == "assistant":
                content = event.get("content")
                if isinstance(content, str):
                    messages.append(content)
            elif kind == "error" and event.get("severity") == "error":
                error = _message(event)
            elif kind == "result":
                stats = event.get("stats")
                total = stats.get("total_tokens") if is_object(stats) else None
                tokens = total if type(total) is int else None
                paths = _opened_paths(events)
                if event.get("status") != "success":
                    reason = _message(event.get("error")) or error
                    return Reply(reason, True, tokens, opened_paths=paths)
                text = "".join(messages)
                return Reply(text, False, tokens, opened_paths=paths) if text else None
        return None


def _message(value: object) -> str:
    message = value.get("message") if is_object(value) else None
    return message if isinstance(message, str) else ""


def _opened_paths(events: Sequence[dict[str, object]]) -> tuple[str, ...]:
    found: list[str] = []
    reads: dict[str, str] = {}
    for event in events:
        tool_id = event.get("tool_id")
        if not isinstance(tool_id, str):
            continue
        if event.get("type") == "tool_use" and event.get("tool_name") == "read_file":
            parameters = event.get("parameters")
            path = parameters.get("file_path") if is_object(parameters) else None
            if isinstance(path, str) and path:
                reads[tool_id] = path
        elif event.get("type") == "tool_result" and event.get("status") == "success":
            path = reads.get(tool_id)
            if path is not None and path not in found:
                found.append(path)
    return tuple(found)
