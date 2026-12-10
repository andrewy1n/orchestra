"""Run a job with `cursor-agent -p`."""

from __future__ import annotations

from typing import ClassVar

from orchestra.conductor.agents.base import CliAdapter, Reply, is_object
from orchestra.conductor.agents.types import AgentJob
from orchestra.tools.cli_tool import CliTool, read_json

_PROMPT_LIMIT = 100_000


class _Cursor(CliTool):
    executable: ClassVar[str] = "cursor-agent"


class CursorAdapter(CliAdapter):
    name: ClassVar[str] = "cursor"
    cli: ClassVar[type[CliTool]] = _Cursor

    def arguments(self, job: AgentJob, prompt: str) -> list[str]:
        args = ["-p", "--output-format", "json", "--trust"]
        if job.model:
            args += ["--model", job.model]
        directories = list(job.extra_dirs)
        if len(prompt.encode("utf-8")) > _PROMPT_LIMIT:
            directories.append(job.prompt_file.parent)
            prompt = f"Read the file {job.prompt_file} and follow the instructions in it."
        for directory in directories:
            args += ["--add-dir", str(directory)]
        args += ["--mode", "ask"] if job.tools == "read-only" else ["--force"]
        return [*args, "--", prompt]

    def stdin(self, prompt: str) -> str:
        return ""

    def read(self, stdout: str) -> Reply | None:
        value = read_json(stdout)
        if not is_object(value) or value.get("type") != "result":
            return None
        text = value.get("result")
        return Reply(
            text if isinstance(text, str) else str(value.get("subtype", "")),
            value.get("is_error") is not False,
        )
