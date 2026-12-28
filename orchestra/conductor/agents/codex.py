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
from orchestra.conductor.agents.base import CliAdapter, Reply, is_object
from orchestra.conductor.agents.types import AgentJob
from orchestra.tools.cli_tool import CliTool, read_json

_JS_TOKEN = re.compile(
    r"""//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|"""
    r"`(?:\\.|[^`\\])*`|[A-Za-z_$][\w$]*|[^\s]"
)
_READ_TOOLS = frozenset({"view_image", "Read", "read", "read_file"})


def _literal(token: str) -> str | None:
    if token.startswith(("'", '"', "`")) and "\\" not in token and "${" not in token:
        return token[1:-1]
    return None


def _string_list(tokens: list[str], start: int) -> tuple[tuple[str, ...] | None, int]:
    if start >= len(tokens) or tokens[start] != "[":
        return None, start
    values: list[str] = []
    index = start + 1
    while index < len(tokens):
        if tokens[index] == "]":
            return tuple(values), index + 1
        value = _literal(tokens[index])
        if value is None:
            return None, start
        values.append(value)
        index += 1
        if index < len(tokens) and tokens[index] == ",":
            index += 1
            continue
        if index < len(tokens) and tokens[index] == "]":
            return tuple(values), index + 1
        return None, start
    return None, start


def _string_expression(
    tokens: list[str],
    start: int,
    constants: Mapping[str, str],
    loops: Mapping[str, tuple[str, ...]] | None = None,
) -> tuple[str | None, int]:
    values, end = _path_values(tokens, start, constants, loops or {})
    if len(values) == 1:
        return values[0], end
    return None, end


def _path_values(
    tokens: list[str],
    start: int,
    constants: Mapping[str, str],
    loops: Mapping[str, tuple[str, ...]],
) -> tuple[tuple[str, ...], int]:
    parts: list[tuple[str, ...]] = []
    for index in range(start, len(tokens), 2):
        token = tokens[index]
        literal = _literal(token)
        if literal is not None:
            part: tuple[str, ...] | None = (literal,)
        elif token in loops:
            part = loops[token]
        else:
            found = constants.get(token)
            part = (found,) if found is not None else None
        if part is None:
            return (), index
        parts.append(part)
        end = index + 1
        if end == len(tokens) or tokens[end] != "+":
            values: tuple[str, ...] = ("",)
            for choices in parts:
                values = tuple(prefix + choice for prefix in values for choice in choices)
            return values, end
    return (), len(tokens)


def _exec_image_paths(code: str) -> Generator[str]:
    # Resolve string constants and concatenation without executing session input.
    matches = [match for match in _JS_TOKEN.finditer(code) if not match[0].startswith(("//", "/*"))]
    tokens = [match[0] for match in matches]
    constants: dict[str, str] = {}
    arrays: dict[str, tuple[str, ...]] = {}
    loops: dict[str, tuple[str, ...]] = {}
    for index, token in enumerate(tokens):
        if token == "const" and tokens[index + 2 : index + 3] == ["="]:
            name = tokens[index + 1]
            listed, list_end = _string_list(tokens, index + 3)
            if listed is not None and (
                list_end == len(tokens) or tokens[list_end] in {";", ",", ")", "}"}
            ):
                arrays[name] = listed
                constants.pop(name, None)
            else:
                value, end = _string_expression(tokens, index + 3, constants)
                if value is not None and (
                    end == len(tokens)
                    or tokens[end] in {";", ","}
                    or (
                        tokens[end] in {"await", "const", "for"}
                        and "\n" in code[matches[end - 1].end() : matches[end].start()]
                    )
                ):
                    constants[name] = value
                    arrays.pop(name, None)
                else:
                    constants.pop(name, None)
                    arrays.pop(name, None)
        if (
            index + 4 < len(tokens)
            and tokens[index : index + 3] == ["for", "(", "const"]
            and tokens[index + 4] == "of"
        ):
            name = tokens[index + 3]
            listed, _end = _string_list(tokens, index + 5)
            if listed is None and index + 5 < len(tokens):
                listed = arrays.get(tokens[index + 5])
            if listed:
                loops[name] = listed
        if tokens[index : index + 7] == ["tools", ".", "view_image", "(", "{", "path", ":"]:
            values, end = _path_values(tokens, index + 7, constants, loops)
            if values and tokens[end : end + 2] in (["}", ")"], [",", "}"]):
                yield from values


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
    match event:
        case {"type": "item.completed", "item": fields}:
            pass
        case {"type": "response_item", "payload": fields}:
            pass
        case _:
            return
    if not is_object(fields) or fields.get("status") in ("failed", "in_progress"):
        return
    kind = str(fields.get("type") or "")
    tool = str(fields.get("tool") or fields.get("name") or "")
    if kind in {"image_view", "imageView", "file_read"} or (
        kind in {"function_call", "mcp_tool_call"} and tool in _READ_TOOLS
    ):
        _remember(fields.get("path"), found)
        _remember(_arguments_path(fields.get("arguments")), found)
        _remember(_arguments_path(fields.get("input")), found)
    if kind == "custom_tool_call" and tool == "exec":
        code = fields.get("input")
        if isinstance(code, str):
            for path in _exec_image_paths(code):
                _remember(path, found)


def _collect_codex_session_paths(thread_id: str, found: list[str]) -> None:
    home = (
        Path(os.environ["CODEX_HOME"]) if os.environ.get("CODEX_HOME") else Path.home() / ".codex"
    )
    sessions = home / "sessions"
    if not sessions.is_dir():
        return
    for path in sessions.glob(f"**/rollout-*-{thread_id}.jsonl"):
        for line in path.read_text(encoding="utf-8").splitlines():
            event = read_json(line)
            if is_object(event):
                _collect_codex_paths(event, found)
