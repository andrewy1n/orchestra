"""Read the JSON-lines transcript of an agent job as one conversation.

Claude, Cursor, Codex and OpenCode each write their own event shapes. A transcript grows while the job
runs, so a reader continues from the byte offset of its last answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Literal, TypeGuard

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.conductor.agents.runs import event_time
from orchestra.tools.cli_tool import read_json

EntryKind = Literal["say", "tool", "error", "raw"]
Verb = Literal["Run", "Read", "Search", "Edit", "Delete", "Use"]
OUTPUT_LIMIT = 4000
_LABEL_LIMIT = 2000
_WORKTREE = re.compile(r"(?:/[\w.@+-]+)+/\.worktrees/[\w.@+-]+(?:/|(?=[\s;:'\"]|$))")
_LEADING_CD = re.compile(r"^cd\s+\S*\s*(?:;|&&)\s*")
_SHELL = re.compile(r"^/(?:usr/)?bin/(?:zsh|bash|sh)\s+-l?c\s+(['\"])([\s\S]*)\1$")
_CURSOR_VERBS: dict[str, Verb] = {
    "readToolCall": "Read",
    "grepToolCall": "Search",
    "globToolCall": "Search",
    "shellToolCall": "Run",
    "editToolCall": "Edit",
    "writeToolCall": "Edit",
    "deleteToolCall": "Delete",
}
_CLAUDE_VERBS: dict[str, Verb] = {
    "Bash": "Run",
    "Read": "Read",
    "Grep": "Search",
    "Glob": "Search",
    "Edit": "Edit",
    "MultiEdit": "Edit",
    "Write": "Edit",
}
_OPENCODE_VERBS: dict[str, Verb] = {
    "shell": "Run",
    "read": "Read",
    "grep": "Search",
    "glob": "Search",
    "edit": "Edit",
    "write": "Edit",
    "patch": "Edit",
}
_LABEL_KEYS = (
    "command",
    "path",
    "file_path",
    "pattern",
    "globPattern",
    "query",
    "description",
    "toolName",
    "url",
)


@dataclass(frozen=True, kw_only=True)
class VerdictFinding:
    kind: str
    severity: str
    blocking: bool
    observed: str
    expected: str
    consequence: str
    locations: tuple[str, ...]


@dataclass(frozen=True, kw_only=True)
class VerdictNote:
    label: str
    text: str


@dataclass(frozen=True, kw_only=True)
class Verdict:
    passed: bool
    findings: tuple[VerdictFinding, ...]
    notes: tuple[VerdictNote, ...]


@dataclass(frozen=True, kw_only=True)
class ConversationEntry:
    """One message or one tool call. `at` and `ended_at` are None when the runner logs no time."""

    id: str
    kind: EntryKind
    at: float | None = None
    text: str = ""
    verb: Verb | None = None
    running: bool = False
    ended_at: float | None = None
    output: str = ""
    failed: bool = False
    exit_code: int | None = None
    added: int = 0
    removed: int = 0
    verdict: Verdict | None = None


@dataclass(frozen=True, kw_only=True)
class ToolEnd:
    """The end of a tool call that an earlier part of the transcript started."""

    id: str
    ended_at: float | None
    output: str
    failed: bool
    exit_code: int | None
    added: int = 0
    removed: int = 0


@dataclass
class _Reading:
    entries: list[ConversationEntry] = field(default_factory=list)
    ends: list[ToolEnd] = field(default_factory=list)
    open: dict[str, int] = field(default_factory=dict)
    raw: list[str] = field(default_factory=list)
    final: str = ""

    def start(self, entry: ConversationEntry) -> None:
        self.open[entry.id] = len(self.entries)
        self.entries.append(entry)

    def end(self, end: ToolEnd) -> None:
        index = self.open.pop(end.id, None)
        if index is None:
            self.ends.append(end)
            return
        started = self.entries[index]
        self.entries[index] = replace(
            started,
            running=False,
            ended_at=end.ended_at,
            output=end.output or started.output,
            failed=end.failed,
            exit_code=end.exit_code,
            added=end.added or started.added,
            removed=end.removed or started.removed,
        )


@dataclass(frozen=True, kw_only=True)
class ConversationPart:
    entries: tuple[ConversationEntry, ...]
    ends: tuple[ToolEnd, ...]
    offset: int


def read_conversation(raw: bytes, offset: int = 0) -> ConversationPart:
    """Read whole lines of `raw`, which starts at byte `offset` of the transcript."""
    size = raw.rfind(b"\n") + 1
    if size < len(raw) and (size == offset == 0 or _object(_line(raw[size:])) is not None):
        size = len(raw)
    reading = _Reading()
    at = offset
    for line in raw[:size].splitlines(keepends=True):
        _read_line(reading, _line(line), str(at))
        at += len(line)
    _flush_raw(reading, str(at))
    if offset == 0 and reading.final and not any(e.kind == "say" for e in reading.entries):
        reading.entries.append(ConversationEntry(id="result", kind="say", text=reading.final))
    return ConversationPart(
        entries=tuple(reading.entries), ends=tuple(reading.ends), offset=offset + size
    )


def _line(raw: bytes) -> str:
    return raw.decode("utf-8", errors="replace").strip()


def _object(line: str) -> JsonObject | None:
    if not line.startswith("{"):
        return None
    value = read_json(line)
    return value if isinstance(value, dict) else None


def _read_line(reading: _Reading, line: str, key: str) -> None:
    event = _object(line)
    if event is None:
        if line:
            reading.raw.append(line)
        return
    _flush_raw(reading, key)
    kind = _text(event, "type")
    if kind == "assistant":
        _assistant(reading, event, key)
    elif kind == "user":
        _tool_results(reading, event)
    elif kind == "tool_call":
        _cursor_call(reading, event, key)
    elif kind == "text":
        _opencode_text(reading, event, key)
    elif kind == "tool_use":
        _opencode_call(reading, event, key)
    elif kind in ("item.started", "item.completed"):
        _codex_item(reading, event, key, done=kind == "item.completed")
    elif kind in ("error", "turn.failed"):
        message = _text(event, "message") or _text(_child(event, "error"), "message")
        if message:
            reading.entries.append(
                ConversationEntry(id=key, kind="error", at=_moment(event), text=message)
            )
    elif kind == "result":
        text = _text(event, "result")
        if event.get("is_error") is True:
            reading.entries.append(
                ConversationEntry(
                    id=key, kind="error", text=text or _text(event, "subtype") or "The job failed."
                )
            )
        else:
            reading.final = text


def _flush_raw(reading: _Reading, key: str) -> None:
    if reading.raw:
        text = "\n".join(reading.raw)[-OUTPUT_LIMIT:]
        reading.entries.append(ConversationEntry(id=f"raw-{key}", kind="raw", text=text))
        reading.raw.clear()


def _assistant(reading: _Reading, event: JsonObject, key: str) -> None:
    at = _moment(event)
    for index, block in enumerate(_blocks(event)):
        text = _text(block, "text").strip()
        if _text(block, "type") == "text" and text:
            reading.entries.append(
                ConversationEntry(id=f"{key}-{index}", kind="say", at=at, text=text)
            )
        elif _text(block, "type") == "tool_use":
            name = _text(block, "name")
            given = _child(block, "input")
            verb = _CLAUDE_VERBS.get(name, "Use")
            diff, added, removed = _claude_diff(given) if verb == "Edit" else ("", 0, 0)
            reading.start(
                ConversationEntry(
                    id=_text(block, "id") or f"{key}-{index}",
                    kind="tool",
                    at=at,
                    verb=verb,
                    text=_label(given, name),
                    running=True,
                    output=diff,
                    added=added,
                    removed=removed,
                )
            )


def _claude_diff(given: JsonObject) -> tuple[str, int, int]:
    edits = given.get("edits")
    changes = [item for item in edits if isinstance(item, dict)] if _is_list(edits) else [given]
    lines: list[str] = []
    added = removed = 0
    for change in changes:
        old = _text(change, "old_string").splitlines()
        new = (_text(change, "new_string") or _text(change, "content")).splitlines()
        lines += [f"-{line}" for line in old] + [f"+{line}" for line in new]
        added += len(new)
        removed += len(old)
    return "\n".join(lines)[:OUTPUT_LIMIT], added, removed


def _tool_results(reading: _Reading, event: JsonObject) -> None:
    for block in _blocks(event):
        if _text(block, "type") != "tool_result":
            continue
        key = _text(block, "tool_use_id")
        index = reading.open.get(key)
        content = block.get("content")
        if _is_list(content):
            texts = [_text(part, "text") for part in content if isinstance(part, dict)]
            output = "\n".join(filter(None, texts))
        else:
            output = content if isinstance(content, str) else ""
        failed = block.get("is_error") is True
        verb = None if index is None else reading.entries[index].verb
        keep = failed or verb in (None, "Run", "Use")
        reading.end(
            ToolEnd(
                id=key,
                ended_at=_moment(event),
                output=output[-OUTPUT_LIMIT:] if keep else "",
                failed=failed,
                exit_code=_claude_exit(output) if failed else None,
            )
        )


def _claude_exit(output: str) -> int | None:
    found = re.match(r"Exit code (\d+)", output)
    return int(found.group(1)) if found else None


def _cursor_call(reading: _Reading, event: JsonObject, key: str) -> None:
    call = _child(event, "tool_call")
    name = next((item for item in call if item.endswith("ToolCall")), "")
    body = _child(call, name)
    verb = _CURSOR_VERBS.get(name, "Use")
    call_id = _text(event, "call_id") or key
    at = _moment(event)
    if _text(event, "subtype") == "started":
        reading.start(
            ConversationEntry(
                id=call_id,
                kind="tool",
                at=at,
                verb=verb,
                text=_label(_child(body, "args"), name.removesuffix("ToolCall")),
                running=True,
            )
        )
        return
    result = _child(body, "result")
    success = _child(result, "success")
    failures = [item for item in result.values() if isinstance(item, dict)]
    outcome = success or (failures[0] if failures else success)
    exit_code = _whole(outcome, "exitCode")
    if verb == "Edit":
        output = _text(outcome, "diffString")[:OUTPUT_LIMIT]
    elif verb == "Run":
        printed = (_text(outcome, "stdout"), _text(outcome, "stderr"))
        output = ("\n".join(filter(None, printed)) or _text(outcome, "interleavedOutput"))[
            -OUTPUT_LIMIT:
        ]
    else:
        output = ""
    if "success" not in result:
        output = output or _text(outcome, "error") or _text(outcome, "message")
    reading.end(
        ToolEnd(
            id=call_id,
            ended_at=at,
            output=_short_paths(output),
            failed="success" not in result or bool(exit_code),
            exit_code=exit_code,
            added=_whole(outcome, "linesAdded") or 0,
            removed=_whole(outcome, "linesRemoved") or 0,
        )
    )


def _opencode_text(reading: _Reading, event: JsonObject, key: str) -> None:
    text = _text(_child(event, "part"), "text").strip()
    if text:
        reading.entries.append(
            ConversationEntry(id=key, kind="say", at=_milliseconds(event, "timestamp"), text=text)
        )


def _opencode_call(reading: _Reading, event: JsonObject, key: str) -> None:
    part = _child(event, "part")
    state = _child(part, "state")
    given = _child(state, "input")
    details = _child(_child(state, "metadata"), "metadata")
    time = _child(state, "time")
    name = _text(part, "tool")
    verb = _OPENCODE_VERBS.get(name, "Use")
    failed = _text(state, "status") == "error"
    exit_code = _whole(details, "exit")
    output = ""
    added = removed = 0
    if failed:
        output = _text(state, "error") or _text(_child(state, "error"), "message")
        output = output or _text(state, "output")
    elif verb == "Edit":
        output, added, removed = _opencode_diff(details)
    elif verb in ("Run", "Use"):
        output = _text(state, "output")
    reading.entries.append(
        ConversationEntry(
            id=_text(part, "id") or key,
            kind="tool",
            at=_milliseconds(time, "start") or _milliseconds(event, "timestamp"),
            verb=verb,
            text=_label(given, name),
            ended_at=_milliseconds(time, "end"),
            output=_short_paths(
                output[:OUTPUT_LIMIT] if verb == "Edit" else output[-OUTPUT_LIMIT:]
            ),
            failed=failed or bool(exit_code),
            exit_code=exit_code,
            added=added,
            removed=removed,
        )
    )


def _opencode_diff(details: JsonObject) -> tuple[str, int, int]:
    found = details.get("files")
    files = [item for item in found if isinstance(item, dict)] if _is_list(found) else []
    patches = [_text(item, "patch") for item in files]
    hunks = [patch[max(patch.find("@@"), 0) :] for patch in patches]
    return (
        "\n".join(hunks),
        sum(_whole(item, "additions") or 0 for item in files),
        sum(_whole(item, "deletions") or 0 for item in files),
    )


def _codex_item(reading: _Reading, event: JsonObject, key: str, *, done: bool) -> None:
    item = _child(event, "item")
    kind = _text(item, "type")
    item_id = _text(item, "id") or key
    if kind == "agent_message":
        text = _text(item, "text").strip()
        if done and text:
            reading.entries.append(ConversationEntry(id=item_id, kind="say", text=text))
        return
    verb: Verb
    if kind == "command_execution":
        verb, text = "Run", _label(item, "")
    elif kind == "file_change":
        verb, text = "Edit", _codex_files(item)
    elif kind in ("web_search", "mcp_tool_call", "collab_tool_call"):
        verb, text = (
            "Use",
            _label(_child(item, "arguments"), _text(item, "tool"))
            or _label(item, kind.replace("_", " ")),
        )
    else:
        return
    if item_id not in reading.open and not done:
        reading.start(
            ConversationEntry(id=item_id, kind="tool", verb=verb, text=text, running=True)
        )
    if done:
        exit_code = _whole(item, "exit_code")
        reading.end(
            ToolEnd(
                id=item_id,
                ended_at=None,
                output=_text(item, "aggregated_output")[-OUTPUT_LIMIT:],
                failed=bool(exit_code) or _text(item, "status") == "failed",
                exit_code=exit_code,
            )
        )


def _codex_files(item: JsonObject) -> str:
    changes = item.get("changes")
    paths = (
        [_text(change, "path") for change in changes if isinstance(change, dict)]
        if _is_list(changes)
        else []
    )
    return ", ".join(_short_paths(path) for path in paths if path)


def _label(given: JsonObject, name: str) -> str:
    found = next((value for key in _LABEL_KEYS if (value := _text(given, key))), "")
    shell = _SHELL.match(found.strip())
    plain = _short_paths(shell.group(2) if shell else found.strip())
    return (_LEADING_CD.sub("", plain) if "command" in given else plain)[:_LABEL_LIMIT] or name


def _short_paths(text: str) -> str:
    return _WORKTREE.sub("", text)


def _blocks(event: JsonObject) -> list[JsonObject]:
    content = _child(event, "message").get("content")
    return [item for item in content if isinstance(item, dict)] if _is_list(content) else []


def _is_list(value: JsonValue) -> TypeGuard[list[JsonValue]]:
    return isinstance(value, list)


def _child(value: JsonObject, key: str) -> JsonObject:
    found = value.get(key)
    return found if isinstance(found, dict) else {}


def _text(value: JsonObject, key: str) -> str:
    found = value.get(key)
    return found if isinstance(found, str) else ""


def _whole(value: JsonObject, key: str) -> int | None:
    found = value.get(key)
    return found if isinstance(found, int) and not isinstance(found, bool) else None


def _milliseconds(value: JsonObject, key: str) -> float | None:
    found = value.get(key)
    if isinstance(found, int | float) and not isinstance(found, bool):
        return found / 1000
    return None


def _moment(event: JsonObject) -> float | None:
    stamp = _milliseconds(event, "timestamp_ms") or _milliseconds(event, "timestamp")
    if stamp is not None:
        return stamp
    text = _text(event, "timestamp")
    return event_time(text).timestamp() if text else None
