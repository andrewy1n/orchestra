"""Changed files, added lines and hunks of `base...head`, read through `Git`."""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from orchestra.tools import Git, GitResult
from orchestra.tools.errors import ToolError

_HUNK_HEADER = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
_DEV_NULL = "/dev/null"
_STATUS_ORDER = {"A": 0, "M": 1, "D": 2}


@dataclass(frozen=True)
class ChangedFile:
    path: str
    status: str


@dataclass(frozen=True)
class AddedLine:
    path: str
    line: int
    text: str


@dataclass(frozen=True)
class Hunk:
    path: str
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: tuple[str, ...]
    patch: str

    @property
    def added(self) -> tuple[AddedLine, ...]:
        found: list[AddedLine] = []
        number = self.new_start
        for raw in self.lines:
            if raw.startswith("+"):
                found.append(AddedLine(self.path, number, raw[1:]))
                number += 1
            elif raw.startswith(" "):
                number += 1
        return tuple(found)

    @property
    def removed(self) -> tuple[str, ...]:
        return tuple(raw[1:] for raw in self.lines if raw.startswith("-"))


def changed_files(root: Path, base: str, head: str) -> tuple[ChangedFile, ...]:
    out = _checked(Git(root).run("diff", "--name-status", "--no-renames", "-z", f"{base}...{head}"))
    fields = [field for field in out.split("\0") if field]
    files = [
        ChangedFile(path=path, status=status[0])
        for status, path in zip(fields[0::2], fields[1::2], strict=True)
    ]
    return tuple(sorted(files, key=lambda item: (item.path, _STATUS_ORDER.get(item.status, 3))))


def hunks(root: Path, base: str, head: str, paths: Sequence[str] = ()) -> tuple[Hunk, ...]:
    args = ["-c", "core.quotepath=off", "diff", "-U0", "--no-color", "--no-renames"]
    args.append(f"{base}...{head}")
    if paths:
        args.extend(["--", *paths])
    return parse_hunks(_checked(Git(root).run(*args)))


def added_lines(
    root: Path, base: str, head: str, paths: Sequence[str] = ()
) -> tuple[AddedLine, ...]:
    return tuple(line for hunk in hunks(root, base, head, paths) for line in hunk.added)


def parse_hunks(diff_text: str) -> tuple[Hunk, ...]:
    found: list[Hunk] = []
    header: list[str] = []
    old_path = new_path = ""
    current: tuple[int, int, int, int, str] | None = None
    body: list[str] = []

    def close() -> None:
        nonlocal current, body
        if current is not None:
            old_start, old_count, new_start, new_count, title = current
            path = old_path if new_path == _DEV_NULL else new_path
            patch = "\n".join([*header, title, *body]) + "\n"
            found.append(Hunk(path, old_start, old_count, new_start, new_count, tuple(body), patch))
        current = None
        body = []

    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            close()
            header = [line]
            old_path = new_path = ""
        elif current is None and line.startswith("--- "):
            header.append(line)
            old_path = _strip_prefix(line[4:], "a/")
        elif current is None and line.startswith("+++ "):
            header.append(line)
            new_path = _strip_prefix(line[4:], "b/")
        elif line.startswith("@@"):
            close()
            match = _HUNK_HEADER.match(line)
            if match is None:
                raise ValueError(f"unreadable hunk header: {line}")
            old_start, old_count, new_start, new_count = (
                int(match.group(1)),
                int(match.group(2) or 1),
                int(match.group(3)),
                int(match.group(4) or 1),
            )
            current = (old_start, old_count, new_start, new_count, line)
        elif current is None:
            header.append(line)
        elif line[:1] in ("+", "-", " "):
            body.append(line)
    close()
    return tuple(found)


def _strip_prefix(raw: str, prefix: str) -> str:
    text = raw.rstrip("\t")
    if text.startswith('"'):
        text = json.loads(text)
    if text == _DEV_NULL:
        return text
    return text[len(prefix) :] if text.startswith(prefix) else text


def _checked(result: GitResult) -> str:
    if result.returncode != 0:
        raise ToolError(
            f"git diff failed with code {result.returncode}: {result.stderr.strip()}",
            ["git", "diff"],
            result.returncode,
            result.stderr,
        )
    return result.stdout
