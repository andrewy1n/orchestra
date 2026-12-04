from __future__ import annotations

import re
import shlex
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from pathlib import Path

from orchestra.conductor.briefs.command_writes import COMMAND_WRITES
from orchestra.conductor.briefs.render import (
    STEP_TABLE,
    BriefContext,
    Section,
    leading_lines_stripped,
    render_brief,
)

CANON_WRITE_VERBS = frozenset({"create", "update", "supersede"})
_SEPARATORS = frozenset({";", "&", "&&", "|", "||", "(", ")"})
_INLINE = re.compile(r"`([^`\n]+)`")
_WORD = re.compile(r"[a-z][a-z-]*")
PLACEHOLDER = re.compile(r"<([^<>\s](?:[^<>\n]*[^<>\s])?)>")
_HELD = re.compile("\ue000([0-9]+)\ue001")
_REDIRECT = re.compile(r"&?>{1,2}[&|]?|<{1,3}&?|<>")
_DESCRIPTOR = re.compile(r"(?<!\S)[0-9]+(?=[<>])")


@dataclass(frozen=True)
class BriefCommand:
    argv: tuple[str, ...]
    section: str
    line: int
    fenced: bool = False


@dataclass(frozen=True)
class UnsplitCommand:
    source: str
    line: int


@dataclass(frozen=True)
class Extraction:
    commands: tuple[BriefCommand, ...]
    skipped: int
    unsplit: tuple[UnsplitCommand, ...] = ()


def _split(text: str) -> list[str] | None:
    placeholders: list[str] = []

    def hold(match: re.Match[str]) -> str:
        placeholders.append(match.group())
        return f"\ue000{len(placeholders) - 1}\ue001"

    held = _DESCRIPTOR.sub("", PLACEHOLDER.sub(hold, text))
    lexer = shlex.shlex(held, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        tokens = list(lexer)
    except ValueError:
        return None
    return [_HELD.sub(lambda match: placeholders[int(match.group(1))], token) for token in tokens]


def _segments(tokens: list[str]) -> Iterator[tuple[str, ...]]:
    current: list[str] = []
    redirected = False
    for token in tokens:
        if redirected:
            redirected = False
        elif _REDIRECT.fullmatch(token):
            redirected = True
        elif token in _SEPARATORS:
            if current:
                yield tuple(current)
            current = []
        else:
            current.append(token)
    if current:
        yield tuple(current)


def _substitutions(token: str) -> Iterator[str]:
    start = token.find("$(")
    while start >= 0:
        depth = 1
        end = start + 2
        while end < len(token):
            depth += {"(": 1, ")": -1}.get(token[end], 0)
            if depth == 0:
                break
            end += 1
        yield token[start + 2 : end]
        start = token.find("$(", end)


def _mentions_cli(text: str) -> bool:
    return "canon" in text or "orchestra" in text


def _fenced_logical_lines(lines: list[str], start: int) -> Iterator[tuple[int, str, int]]:
    index = start
    while index < len(lines) and not lines[index].lstrip().startswith("```"):
        first = index
        text = lines[index]
        while text.endswith("\\") and index + 1 < len(lines):
            index += 1
            text = text[:-1] + " " + lines[index].strip()
        while _mentions_cli(text) and _split(text) is None and index + 1 < len(lines):
            if lines[index + 1].lstrip().startswith("```"):
                break
            index += 1
            text = text + "\n" + lines[index]
        yield first, text, index
        index += 1


def extract_commands(text: str, section: str) -> Extraction:
    lines = text.splitlines()
    commands: list[BriefCommand] = []
    unsplit: list[UnsplitCommand] = []
    skipped = 0

    def add(source: str, number: int, fenced: bool) -> None:
        nonlocal skipped
        if not _mentions_cli(source):
            return
        tokens = _split(source)
        if tokens is None:
            skipped += 1
            unsplit.append(UnsplitCommand(source, number))
            return
        for argv in _segments(tokens):
            if argv[0] in ("canon", "orchestra"):
                commands.append(BriefCommand(argv, section, number, fenced))
                if _untyped_canon_write(argv):
                    skipped += 1
        for token in tokens:
            for inner in _substitutions(token):
                add(inner, number, fenced)

    index = 0
    while index < len(lines):
        if lines[index].lstrip().startswith("```"):
            last = index
            for first, source, end in _fenced_logical_lines(lines, index + 1):
                add(source, first + 1, True)
                last = end
            index = last + 1 if last > index else index + 1
            while index < len(lines) and not lines[index].lstrip().startswith("```"):
                index += 1
            index += 1
            continue
        for match in _INLINE.finditer(lines[index]):
            add(match.group(1), index + 1, False)
        index += 1
    return Extraction(tuple(commands), skipped, tuple(unsplit))


def _all_sections_context(step: str) -> BriefContext:
    return BriefContext(
        step=step, phase="{phase}", effort="{effort}", stage=None, adapter="github-pr", weight="*"
    )


def section_extraction(step: str, section: Section, source: Path | None = None) -> Extraction:
    """Command lines are line numbers of the section file, not of the rendered brief."""
    text = render_brief(
        _all_sections_context(step), table={step: (Section(section.name),)}, source=source
    )
    stripped = leading_lines_stripped(section.name, source)
    found = extract_commands(text, section.name)
    return Extraction(
        tuple(replace(command, line=command.line + stripped) for command in found.commands),
        found.skipped,
        tuple(replace(command, line=command.line + stripped) for command in found.unsplit),
    )


def _extract_step(
    step: str,
    table: Mapping[str, tuple[Section, ...]] | None,
    source: Path | None,
) -> Extraction:
    commands: list[BriefCommand] = []
    skipped = 0
    for section in (STEP_TABLE if table is None else table).get(step, ()):
        found = section_extraction(step, section, source)
        commands.extend(found.commands)
        skipped += found.skipped
    return Extraction(tuple(commands), skipped)


def brief_commands(
    step: str,
    *,
    table: Mapping[str, tuple[Section, ...]] | None = None,
    source: Path | None = None,
) -> tuple[BriefCommand, ...]:
    return _extract_step(step, table, source).commands


def skipped_lines(
    step: str,
    *,
    table: Mapping[str, tuple[Section, ...]] | None = None,
    source: Path | None = None,
) -> int:
    return _extract_step(step, table, source).skipped


def _canon_types(argv: tuple[str, ...]) -> frozenset[str]:
    if len(argv) < 2 or argv[1] not in CANON_WRITE_VERBS:
        return frozenset()
    for position, token in enumerate(argv):
        if token == "--type" and position + 1 < len(argv):
            return frozenset({argv[position + 1]})
        if token.startswith("--type="):
            return frozenset({token.removeprefix("--type=")})
    return frozenset()


def _untyped_canon_write(argv: tuple[str, ...]) -> bool:
    return (
        argv[0] == "canon"
        and len(argv) > 2
        and argv[1] in CANON_WRITE_VERBS
        and not _canon_types(argv)
    )


def command_words(argv: tuple[str, ...]) -> tuple[str, ...]:
    words: list[str] = []
    for token in argv[1:]:
        if not _WORD.fullmatch(token):
            break
        words.append(token)
    return tuple(words)


def _orchestra_writes(argv: tuple[str, ...]) -> frozenset[str]:
    words = command_words(argv)
    for length in range(len(words), 0, -1):
        writes = COMMAND_WRITES.get(" ".join(words[:length]))
        if writes is not None:
            return frozenset(writes)
    return frozenset()


def command_producers(argv: tuple[str, ...]) -> frozenset[str]:
    if argv[0] == "canon":
        return _canon_types(argv)
    if argv[0] == "orchestra":
        return _orchestra_writes(argv)
    return frozenset()


StageProducers = tuple[tuple[str | None, frozenset[str]], ...]


def stage_producers(
    step: str,
    *,
    adapter: str = "github-pr",
    table: Mapping[str, tuple[Section, ...]] | None = None,
    source: Path | None = None,
) -> StageProducers:
    ctx = BriefContext(
        step=step, phase="{phase}", effort="{effort}", stage=None, adapter=adapter, weight="*"
    )
    by_stage: dict[str | None, frozenset[str]] = {}
    for section in (STEP_TABLE if table is None else table).get(step, ()):
        produced = by_stage.get(section.stage, frozenset())
        if section.when is None or section.when(ctx):
            for command in section_extraction(step, section, source).commands:
                produced |= command_producers(command.argv)
        by_stage[section.stage] = produced
    return tuple(by_stage.items())


def step_producers(
    step: str,
    *,
    adapter: str = "github-pr",
    table: Mapping[str, tuple[Section, ...]] | None = None,
    source: Path | None = None,
) -> frozenset[str]:
    produced: frozenset[str] = frozenset()
    for _, types in stage_producers(step, adapter=adapter, table=table, source=source):
        produced |= types
    return produced
