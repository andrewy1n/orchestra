"""Run a job with `claude -p`."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import ClassVar

from orchestra.conductor.agents.base import CliAdapter, Reply, is_array, is_object
from orchestra.conductor.agents.types import AgentJob
from orchestra.tools.cli_tool import CliTool, read_json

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


def _tokens(usage: object) -> int | None:
    if not is_object(usage):
        return None
    counts = [value for name in _TOKEN_FIELDS if type(value := usage.get(name)) is int]
    return sum(counts) if counts else None


class _Claude(CliTool):
    executable: ClassVar[str] = "claude"


class ClaudeCliAdapter(CliAdapter):
    name: ClassVar[str] = "claude-cli"
    cli: ClassVar[type[CliTool]] = _Claude

    def arguments(self, job: AgentJob, prompt: str) -> list[str]:
        read_only = job.tools == "read-only"
        args = ["-p", "--output-format", "json", "--strict-mcp-config"]
        if job.model:
            args += ["--model", job.model]
        if job.extra_dirs:
            args += ["--add-dir", *map(str, job.extra_dirs)]
        args += ["--allowedTools", _READ_TOOLS if read_only else _EDIT_TOOLS]
        args += ["--disallowedTools", *_DENIED]
        if read_only:
            args += _DENIED_WHEN_READ_ONLY
        return args

    def environment(self) -> Mapping[str, str]:
        return {key: value for key, value in super().environment().items() if key != "CLAUDECODE"}

    def sandbox_setup(
        self, job: AgentJob, scratch: Path, env: Mapping[str, str]
    ) -> tuple[Sequence[Path], Mapping[str, str]]:
        home = Path.home()
        creds = home / ".claude" / ".credentials.json"
        if creds.is_file() or "ANTHROPIC_API_KEY" in env:
            config_dir = scratch / "claude"
            config_dir.mkdir()
            if creds.is_file():
                (config_dir / ".credentials.json").symlink_to(creds)
            return (), {"CLAUDE_CONFIG_DIR": str(config_dir)}
        return (home / ".claude", home / ".claude.json"), {}

    def read(self, stdout: str) -> Reply | None:
        value = read_json(stdout)
        for entry in reversed(value if is_array(value) else [value]):
            if is_object(entry) and entry.get("type") == "result":
                text = entry.get("result")
                cost = entry.get("total_cost_usd")
                return Reply(
                    text if isinstance(text, str) else str(entry.get("subtype", "")),
                    entry.get("is_error") is not False,
                    _tokens(entry.get("usage")),
                    float(cost) if isinstance(cost, (int, float)) else None,
                )
        return None
