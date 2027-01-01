"""Run a job with `claude -p`."""

from __future__ import annotations

import os
import tempfile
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
from orchestra.config.providers import ModelCatalog, ProviderDiscovery, SignInState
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

    def discover(self, cwd: Path) -> ProviderDiscovery:
        missing = self.missing_executable()
        if missing is not None:
            return missing
        sign_in, sign_in_reason = self._sign_in(cwd)
        return ProviderDiscovery(
            installed=True,
            sign_in=sign_in,
            login_instruction="claude auth login",
            models=ModelCatalog.unavailable("claude-cli does not support model discovery"),
            sign_in_reason=sign_in_reason,
        )

    def _sign_in(self, cwd: Path) -> tuple[SignInState, str | None]:
        args = ["auth", "status", "--json"]
        attempt = self.run_discovery(cwd, args)
        if attempt.timed_out or attempt.returncode is None:
            reason = self.discovery_failure_reason(args, attempt)
            return "unavailable", reason or "claude auth status --json failed"
        if attempt.returncode not in (0, 1):
            reason = self.discovery_failure_reason(args, attempt)
            return "unavailable", reason or f"claude exited with code {attempt.returncode}"
        parsed = read_json(attempt.stdout)
        logged_in = parsed.get("loggedIn") if is_object(parsed) else None
        if type(logged_in) is not bool:
            return "unavailable", "claude auth status --json printed unparseable output"
        if logged_in:
            return "signed-in", None
        return "signed-out", None

    def arguments(self, job: AgentJob, prompt: str) -> list[str]:
        read_only = job.tools == "read-only"
        args = ["-p", "--output-format", "stream-json", "--verbose", "--strict-mcp-config"]
        if job.model:
            args += ["--model", job.model]
        if job.extra_dirs:
            args += ["--add-dir", *map(str, job.extra_dirs)]
        args += ["--allowedTools", _READ_TOOLS if read_only else _EDIT_TOOLS]
        args += ["--disallowedTools", *_DENIED]
        if read_only:
            args += _DENIED_WHEN_READ_ONLY
        return args

    def environment(self, job: AgentJob) -> Mapping[str, str]:
        return {
            key: value for key, value in super().environment(job).items() if key != "CLAUDECODE"
        }

    def diagnostic(self, stdout: str, job: AgentJob) -> str:
        return stdout if job.role == "review" else without_events(stdout)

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

    def read(self, stdout: str, job: AgentJob) -> Reply | None:
        del job
        events = json_events(stdout)
        for entry in reversed(events):
            if entry.get("type") == "result":
                text = entry.get("result")
                cost = entry.get("total_cost_usd")
                return Reply(
                    text if isinstance(text, str) else str(entry.get("subtype", "")),
                    entry.get("is_error") is not False,
                    _tokens(entry.get("usage")),
                    float(cost) if isinstance(cost, (int, float)) else None,
                    _claude_opened_paths(events),
                )
        return None


def _claude_opened_paths(events: Sequence[dict[str, object]]) -> tuple[str, ...]:
    found: list[str] = []
    reads: dict[str, str] = {}
    for event in events:
        message = event.get("message")
        content = message.get("content") if is_object(message) else None
        blocks = content if is_array(content) else []
        if event.get("type") == "tool_use":
            blocks = [event]
        for block in blocks:
            if not is_object(block):
                continue
            if block.get("type") == "tool_use" and block.get("name") == "Read":
                tool_id = block.get("id")
                tool_input = block.get("input")
                path = tool_input.get("file_path") if is_object(tool_input) else None
                if isinstance(tool_id, str) and isinstance(path, str) and path:
                    reads[tool_id] = path
            elif block.get("type") == "tool_result" and block.get("is_error") is not True:
                tool_id = block.get("tool_use_id")
                path = reads.get(tool_id) if isinstance(tool_id, str) else None
                if path is not None and path not in found:
                    found.append(path)
    return tuple(found)
