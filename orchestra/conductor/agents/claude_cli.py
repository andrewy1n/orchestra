"""Run a job with `claude -p`."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import ClassVar

from orchestra.conductor.agents.base import CliAdapter, Reply, is_array, is_object
from orchestra.conductor.agents.types import AgentJob
from orchestra.tools.cli_tool import CliTool, read_json

_EDIT_TOOLS = "Read,Edit,Write,Glob,Grep,Bash"
_READ_TOOLS = "Read,Glob,Grep,Bash"
_DENIED = ("Bash(canon *)", "Bash(orchestra *)")
_DENIED_WHEN_READ_ONLY = ("Edit", "Write", "NotebookEdit")
_CARRIED_SETTINGS = ("settings.json", "settings.local.json", "CLAUDE.md")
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


def _atomic_write_private(target: Path, data: bytes) -> None:
    fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.tmp.")
    tmp_path = Path(tmp_name)
    try:
        os.chmod(tmp_path, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp_path, target)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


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

    @contextmanager
    def sandbox_context(
        self, job: AgentJob, scratch: Path, env: Mapping[str, str]
    ) -> Generator[tuple[Sequence[Path], Mapping[str, str]]]:
        home = Path.home()
        claude_dir = home / ".claude"
        creds = claude_dir / ".credentials.json"
        if creds.is_file() or "ANTHROPIC_API_KEY" in env:
            config_dir = scratch / "claude"
            config_dir.mkdir()
            for name in _CARRIED_SETTINGS:
                source = claude_dir / name
                if source.is_file():
                    (config_dir / name).symlink_to(source)
            writable: list[Path] = []
            staged_creds = config_dir / ".credentials.json"
            if creds.is_file():
                staged_creds.symlink_to(creds)
                # Literal file rule so in-place OAuth refreshes write straight through the symlink.
                writable.append(creds)
            try:
                yield tuple(writable), {"CLAUDE_CONFIG_DIR": str(config_dir)}
            finally:
                # If Claude rotated tokens via tmp+rename inside scratch, persist them back.
                if creds.is_file() and not staged_creds.is_symlink() and staged_creds.is_file():
                    _atomic_write_private(creds, staged_creds.read_bytes())
            return
        # Keychain-auth hosts (no .credentials.json or ANTHROPIC_API_KEY) share ~/.claude and
        # ~/.claude.json; see docs/deliver.md for the parallel-job race limitation.
        shared = tuple(path for path in (claude_dir, home / ".claude.json") if path.exists())
        yield shared, {}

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
