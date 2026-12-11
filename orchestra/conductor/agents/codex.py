"""Run a job with `codex exec`."""

from __future__ import annotations

import json
import os
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import ClassVar

from orchestra.canon.job import JOB_ENV
from orchestra.conductor.agents.base import CliAdapter, Reply, is_object
from orchestra.conductor.agents.types import AgentJob
from orchestra.tools.cli_tool import CliTool, read_json


def _cache_directory() -> Path:
    configured = os.environ.get("XDG_CACHE_HOME")
    return Path(configured) if configured else Path.home() / ".cache"


def _overrides() -> list[str]:
    roots = json.dumps([str(_cache_directory())], ensure_ascii=False)
    values = (
        f'shell_environment_policy.set.{JOB_ENV}="1"',
        "sandbox_workspace_write.network_access=true",
        f"sandbox_workspace_write.writable_roots={roots}",
    )
    return [argument for value in values for argument in ("-c", value)]


def _tokens(usage: object) -> int | None:
    if not is_object(usage):
        return None
    counts = [
        value for name in ("input_tokens", "output_tokens") if type(value := usage.get(name)) is int
    ]
    return sum(counts) if counts else None


def _message(value: object) -> str:
    message = value.get("message") if is_object(value) else None
    return message if isinstance(message, str) else ""


class _Codex(CliTool):
    executable: ClassVar[str] = "codex"


class CodexAdapter(CliAdapter):
    name: ClassVar[str] = "codex"
    cli: ClassVar[type[CliTool]] = _Codex

    def arguments(self, job: AgentJob, prompt: str) -> list[str]:
        args = ["exec", "--json", "--ignore-user-config", "-C", str(job.cwd)]
        if job.model:
            args += ["--model", job.model]
        for directory in job.extra_dirs:
            args += ["--add-dir", str(directory)]
        if job.sandbox:
            args += [
                "--sandbox",
                "danger-full-access",
                "-c",
                f'shell_environment_policy.set.{JOB_ENV}="1"',
            ]
            return [*args, "-"]
        args += ["--sandbox", "read-only" if job.tools == "read-only" else "workspace-write"]
        return [*args, *_overrides(), "-"]

    @contextmanager
    def sandbox_context(
        self, job: AgentJob, scratch: Path, env: Mapping[str, str]
    ) -> Generator[tuple[Sequence[Path], Mapping[str, str]]]:
        codex_home = Path(env["CODEX_HOME"]) if env.get("CODEX_HOME") else Path.home() / ".codex"
        yield (codex_home,) if codex_home.exists() else (), {}

    def read(self, stdout: str) -> Reply | None:
        text: str | None = None
        error: str | None = None
        completed = False
        tokens: int | None = None
        for line in stdout.splitlines():
            event = read_json(line)
            if not is_object(event):
                continue
            kind = event.get("type")
            item = event.get("item")
            if kind == "item.completed" and is_object(item) and item.get("type") == "agent_message":
                found = item.get("text")
                text = found if isinstance(found, str) else text
            elif kind == "turn.completed":
                completed, error = True, None
                tokens = _tokens(event.get("usage"))
            elif kind == "turn.failed":
                completed, error = False, _message(event.get("error"))
            elif kind == "error":
                error = _message(event)
        if error is not None:
            return Reply(error, True)
        if completed and text is not None:
            return Reply(text, False, tokens)
        return None
