"""Run a job with `codex exec`."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import ClassVar

from orchestra.canon.job import JOB_ENV
from orchestra.conductor.agents.base import CliAdapter, Reply, is_array, is_object
from orchestra.conductor.agents.types import AgentJob
from orchestra.tools.cli_tool import CliTool, read_json

_IDENTIFIER = r"[A-Za-z_$][\w$]*"
_LITERAL = r"""(?:"[^"\\\r\n]*"|\x27[^\x27\\\r\n]*\x27)"""
_ARRAY = rf"\[\s*(?:{_LITERAL}\s*(?:,\s*{_LITERAL}\s*)*,?\s*)?\]"
_TERM = rf"(?:{_LITERAL}|{_IDENTIFIER})"
_END = r"(?:[ \t]*;|[ \t]*(?=\r?\n|$))"
_CONST = re.compile(rf"const\s+({_IDENTIFIER})\s*=\s*({_ARRAY}|{_TERM}(?:\s*\+\s*{_TERM})*){_END}")
_LOOP = re.compile(
    rf"for\s*\(\s*const\s+({_IDENTIFIER})\s+of\s+({_ARRAY}|{_IDENTIFIER})\s*\)\s*\{{"
)
_BREAK = re.compile(r"break\b\s*;?\s*}")
_EMIT = re.compile(
    rf"image\s*\(\s*\(\s*await\s+tools\.view_image\s*\(\s*\{{\s*path\s*:\s*"
    rf"({_TERM}(?:\s*\+\s*{_TERM})*)\s*,?\s*\}}\s*\)\s*\)\.image_url\s*\){_END}"
)
_TERMS = re.compile(_TERM)
_LITERALS = re.compile(_LITERAL)
_READ_TOOLS = frozenset({"view_image", "Read", "read", "read_file"})
_SESSION_FIELDS = "payload"


def _expression(expression: str, bindings: Mapping[str, str | tuple[str, ...]]) -> str | None:
    parts: list[str] = []
    for term in _TERMS.findall(expression):
        value = term[1:-1] if term.startswith(('"', "'")) else bindings.get(term)
        if not isinstance(value, str):
            return None
        parts.append(value)
    return "".join(parts)


def _array(expression: str) -> tuple[str, ...]:
    return tuple(literal[1:-1] for literal in _LITERALS.findall(expression))


def _exec_image_paths(code: str, image_count: int) -> list[str]:
    # The rollout records images in emission order without their source paths.
    paths: list[str] = []

    def block(
        source: str, bindings: dict[str, str | tuple[str, ...]], *, loop: bool
    ) -> tuple[str, bool] | None:
        declared: set[str] = set()
        while source := source.lstrip():
            if loop and source.startswith("}"):
                return source[1:], False
            if loop and (stop := _BREAK.match(source)):
                return source[stop.end() :], True
            if match := _CONST.match(source):
                name, value = match[1], match[2]
                if name in declared:
                    return None
                declared.add(name)
                resolved: str | tuple[str, ...] | None = (
                    _array(value) if value.startswith("[") else _expression(value, bindings)
                )
                if resolved is None:
                    return None
                bindings[name] = resolved
            elif match := _EMIT.match(source):
                opened = _expression(match[1], bindings)
                if opened is None:
                    return None
                paths.append(opened)
                if len(paths) > image_count:
                    return None
            elif not loop and (match := _LOOP.match(source)):
                name, iterable = match[1], match[2]
                values = _array(iterable) if iterable.startswith("[") else bindings.get(iterable)
                if not isinstance(values, tuple) or not values:
                    return None
                body = source[match.end() :]
                remaining = body
                for value in values:
                    stepped = block(body, {**bindings, name: value}, loop=True)
                    if stepped is None:
                        return None
                    remaining, stopped = stepped
                    if stopped:
                        break
                source = remaining
                continue
            else:
                return None
            source = source[match.end() :]
        if loop:
            return None
        return source, False

    if block(code, {}, loop=False) is None:
        return []
    return paths if len(paths) == image_count else []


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

    def read(self, stdout: str, job: AgentJob) -> Reply | None:
        text: str | None = None
        error: str | None = None
        completed = False
        tokens: int | None = None
        thread_id: str | None = None
        opened: list[str] = []
        for line in stdout.splitlines():
            event = read_json(line)
            if not is_object(event):
                continue
            kind = event.get("type")
            item = event.get("item")
            if kind == "thread.started":
                found_id = event.get("thread_id")
                thread_id = found_id if isinstance(found_id, str) else thread_id
            _collect_codex_paths(event, opened)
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
        if thread_id and job.role == "review":
            _collect_codex_session_paths(thread_id, opened)
        paths = tuple(opened)
        if error is not None:
            return Reply(error, True, opened_paths=paths)
        if completed and text is not None:
            return Reply(text, False, tokens, opened_paths=paths)
        return None


def _remember(path: object, found: list[str]) -> None:
    if isinstance(path, str) and path and path not in found:
        found.append(path)


def _arguments_path(value: object) -> object:
    if isinstance(value, str):
        parsed = read_json(value)
        value = parsed if is_object(parsed) else value
    if is_object(value):
        return value.get("path") or value.get("file_path")
    return None


def _collect_codex_paths(event: dict[str, object], found: list[str]) -> None:
    fields = event.get("item")
    if (
        event.get("type") != "item.completed"
        or not is_object(fields)
        or fields.get("status") in ("failed", "in_progress")
    ):
        return
    kind = fields.get("type")
    tool = fields.get("tool") or fields.get("name")
    if kind in ("image_view", "imageView", "file_read") or (
        kind == "mcp_tool_call" and tool in _READ_TOOLS and fields.get("status") == "completed"
    ):
        _remember(fields.get("path"), found)
        _remember(_arguments_path(fields.get("arguments")), found)
        _remember(_arguments_path(fields.get("input")), found)


def _collect_codex_session_paths(thread_id: str, found: list[str]) -> None:
    home = (
        Path(os.environ["CODEX_HOME"]) if os.environ.get("CODEX_HOME") else Path.home() / ".codex"
    )
    sessions = home / "sessions"
    if not sessions.is_dir():
        return
    for path in sessions.glob(f"**/rollout-*-{thread_id}.jsonl"):
        pending: dict[str, dict[str, object]] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            event = read_json(line)
            if not is_object(event) or event.get("type") != "response_item":
                continue
            fields = event.get(_SESSION_FIELDS)
            if not is_object(fields) or not isinstance(call_id := fields.get("call_id"), str):
                continue
            kind = fields.get("type")
            if kind in ("function_call", "custom_tool_call"):
                pending[call_id] = fields
                continue
            if kind not in ("function_call_output", "custom_tool_call_output"):
                continue
            call = pending.pop(call_id, None)
            output = fields.get("output")
            if (
                call is None
                or call.get("status") in ("failed", "in_progress")
                or fields.get("status") == "failed"
                or not is_array(output)
            ):
                continue
            images = sum(
                1
                for item in output
                if is_object(item)
                and item.get("type") == "input_image"
                and isinstance(url := item.get("image_url"), str)
                and url.startswith("data:")
            )
            if not images:
                continue
            if (
                kind == "function_call_output"
                and call.get("type") == "function_call"
                and call.get("name") == "view_image"
            ):
                _remember(_arguments_path(call.get("arguments")), found)
            if (
                kind == "custom_tool_call_output"
                and call.get("type") == "custom_tool_call"
                and call.get("name") == "exec"
                and isinstance(code := call.get("input"), str)
                and any(
                    is_object(item)
                    and item.get("type") == "input_text"
                    and isinstance(message := item.get("text"), str)
                    and message.startswith("Script completed\n")
                    for item in output
                )
            ):
                for opened_path in _exec_image_paths(code, images):
                    _remember(opened_path, found)
