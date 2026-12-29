"""Run a job with `codex exec`."""

from __future__ import annotations

import base64
import json
import os
import re
from collections import Counter
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import ClassVar
from urllib.parse import unquote

from orchestra.canon.job import JOB_ENV
from orchestra.conductor.agents.base import CliAdapter, Reply, is_array, is_object
from orchestra.conductor.agents.types import AgentJob
from orchestra.tools.cli_tool import CliTool, read_json

_SESSION_FIELDS = "payload"
_THREAD_ID = re.compile(r"[A-Za-z0-9-]+")
_TOOL_OUTPUTS = ("custom_tool_call_output", "function_call_output")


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
        codex_home = _codex_home(env)
        yield (codex_home,) if codex_home.exists() else (), {}

    def read(self, stdout: str, job: AgentJob) -> Reply | None:
        text: str | None = None
        error: str | None = None
        completed = False
        tokens: int | None = None
        thread_id: str | None = None
        for line in stdout.split("\n"):
            event = read_json(line)
            if not is_object(event):
                continue
            kind = event.get("type")
            item = event.get("item")
            if kind == "thread.started":
                found_id = event.get("thread_id")
                thread_id = found_id if isinstance(found_id, str) else thread_id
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
        paths = (
            _session_opened_paths(thread_id, job.cwd) if thread_id and job.role == "review" else ()
        )
        if error is not None:
            return Reply(error, True, opened_paths=paths)
        if completed and text is not None:
            return Reply(text, False, tokens, opened_paths=paths)
        return None


def _codex_home(env: Mapping[str, str]) -> Path:
    return Path(env["CODEX_HOME"]) if env.get("CODEX_HOME") else Path.home() / ".codex"


def _session_entries(thread_id: str) -> list[tuple[object, dict[str, object]]]:
    sessions = _codex_home(os.environ) / "sessions"
    if not _THREAD_ID.fullmatch(thread_id) or not sessions.is_dir():
        return []
    entries: list[tuple[object, dict[str, object]]] = []
    for path in sorted(sessions.glob(f"**/rollout-*-{thread_id}.jsonl"))[-1:]:
        for line in path.read_text(encoding="utf-8").split("\n"):
            event = read_json(line)
            if not is_object(event):
                continue
            fields = event.get(_SESSION_FIELDS)
            if is_object(fields):
                entries.append((event.get("type"), fields))
    return entries


def _uri_path(uri: object) -> str | None:
    if not isinstance(uri, str) or not uri.startswith("file:///"):
        return None
    return unquote(uri.removeprefix("file://"))


def _call_path(arguments: object, cwd: Path) -> str | None:
    fields = read_json(arguments) if isinstance(arguments, str) else arguments
    path = fields.get("path") if is_object(fields) else None
    return str(cwd / path) if isinstance(path, str) and path else None


def _emitted_images(output: object) -> list[str]:
    if not is_array(output):
        return []
    encoded: list[str] = []
    for item in output:
        if not is_object(item) or item.get("type") != "input_image":
            continue
        url = item.get("image_url")
        if not isinstance(url, str):
            continue
        header, _, data = url.partition(",")
        if header.startswith("data:") and header.endswith(";base64") and data:
            encoded.append(data)
    return encoded


def _session_opened_paths(thread_id: str, cwd: Path) -> tuple[str, ...]:
    """Credit each viewed image whose bytes a tool output returned to the model."""
    found: list[str] = []
    pending = [thread_id]
    seen: set[str] = set()
    while pending:
        current = pending.pop(0)
        if current in seen:
            continue
        seen.add(current)
        viewed: list[str] = []
        called: list[str] = []
        emitted: Counter[str] = Counter()
        for kind, fields in _session_entries(current):
            if kind == "event_msg" and fields.get("type") == "item_completed":
                item = fields.get("item")
                if not is_object(item):
                    continue
                if item.get("type") == "ImageView" and (path := _uri_path(item.get("path"))):
                    viewed.append(path)
                child = item.get("agent_thread_id")
                if item.get("type") == "SubAgentActivity" and isinstance(child, str):
                    pending.append(child)
            elif kind == "response_item":
                if fields.get("type") in _TOOL_OUTPUTS:
                    emitted.update(_emitted_images(fields.get("output")))
                elif (
                    fields.get("type") == "function_call"
                    and fields.get("name") == "view_image"
                    and (path := _call_path(fields.get("arguments"), cwd))
                ):
                    called.append(path)
        if not emitted:
            continue
        for path in viewed or called:
            image = Path(path)
            if "\0" in path or not image.is_file():
                continue
            data = base64.b64encode(image.read_bytes()).decode("ascii")
            if emitted[data] > 0:
                emitted[data] -= 1
                if path not in found:
                    found.append(path)
    return tuple(found)
