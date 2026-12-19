"""Version 2 blueprint rules: contract lines, proof lines, controlled language, open questions."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from itertools import combinations

from orchestra.canon.sections import body_sections, body_subsections
from orchestra.canon.types import Record
from orchestra.score.planning.blueprint import requirement_entries
from orchestra.score.planning.touches import TouchPattern, overlap, validate_touches
from orchestra.score.planning.work_item import WorkItem, read_work_item

CONTRACT_LINES = ("Pre", "Post", "On-violation")

CONTROLLED_LANGUAGE: dict[str, tuple[str, str]] = {
    "should": ("The parser should reject bad input.", "The parser rejects bad input."),
    "appropriate": (
        "The command prints an appropriate error.",
        "The command prints the missing field name.",
    ),
    "properly": ("The check properly handles an empty file.", "The check returns no problem."),
    "gracefully": (
        "The loader fails gracefully.",
        "The loader returns one problem that names the file.",
    ),
    "as needed": (
        "The planner adds items as needed.",
        "The planner adds one item per requirement.",
    ),
    "etc": (
        "The check reads sections, fields, etc.",
        "The check reads sections and fields.",
    ),
    "and/or": (
        "The rule reads the body and/or the payload.",
        "The rule reads the body or the payload.",
    ),
    "reasonable": (
        "The command exits in a reasonable time.",
        "The command exits in under 2 seconds.",
    ),
    "robust": ("The parser is robust.", "The parser returns a problem for each bad line."),
    "if possible": ("The check names the line if possible.", "The check names the line."),
}

_NONE = "none"
_MARKER = re.compile(r"^[-*][ \t]+(Pre|Post|On-violation):[ \t]*(.*)$")
_BACKTICKED = re.compile(r"`([^`\n]+)`")
_TEST_REFERENCE = re.compile(r"(tests/\S+?\.py)(?:::\S+)?")
_COMMAND_REFERENCE = re.compile(r"(?:uv|uvx|pytest|orchestra|canon|npm)(?: |\Z)")
_NEW_TOUCHPOINT = re.compile(r"^[ \t]*[-*][ \t]+new[ \t]+`([^`\n]+)`", re.MULTILINE)


@dataclass(frozen=True)
class RepoFacts:
    base: str
    merge_base: str
    files: frozenset[str]
    directories: frozenset[str]
    batch_directories: tuple[str, ...] | None
    config_problem: str | None = None


def contract_rule_problems(
    body: str, facts: RepoFacts | None, work_items: Sequence[Record] = ()
) -> list[str]:
    """Problems for a blueprint body at version 2. Without `facts`, no path is looked up."""
    sections = body_sections(body)
    contract = sections.get("Contract", "")
    parts = body_subsections(contract)
    plan = body_subsections(sections.get("Implementation Plan", ""))
    problems = _contract_line_problems(parts.get("Requirements", ""))
    problems.extend(
        _proof_problems(
            parts.get("Requirements", ""),
            parts.get("Proof intent", ""),
            plan.get("Touchpoints", ""),
            facts,
        )
    )
    problems.extend(_touchpoint_problems(plan.get("Touchpoints", ""), facts))
    if "Dependents" in plan:
        problems.extend(_dependents_problems(plan["Dependents"], facts))
    problems.extend(_touches_problems(work_items))
    problems.extend(_language_problems(contract))
    if "Open questions" in plan:
        problems.extend(_open_question_problems(plan["Open questions"]))
    return problems


def _lines(entry: str) -> dict[str, str]:
    found: dict[str, str] = {}
    current: str | None = None
    for line in entry.splitlines():
        marker = _MARKER.match(line)
        if marker is not None:
            name: str = marker.group(1)
            current = name
            found.setdefault(name, marker.group(2).strip())
            continue
        elif current is not None and line.startswith((" ", "\t")) and line.strip():
            found[current] = f"{found[current]} {line.strip()}".strip()
        else:
            current = None
    return found


def _is_none(value: str) -> bool:
    return value.strip().strip("`.").lower() == _NONE


def _contract_line_problems(requirements: str) -> list[str]:
    problems: list[str] = []
    for requirement, entry in requirement_entries(requirements, nested_only=True).items():
        lines = _lines(entry)
        for name in CONTRACT_LINES:
            if not lines.get(name):
                problems.append(f"blueprint: {requirement} is missing the {name}: line")
        if _is_none(lines.get("Post", "")):
            problems.append(f"blueprint: {requirement} has Post: none; state a postcondition")
    return problems


def _new_touchpoints(touchpoints: str) -> tuple[frozenset[str], tuple[str, ...]]:
    paths = _NEW_TOUCHPOINT.findall(touchpoints)
    files = frozenset(path for path in paths if not path.endswith("/"))
    directories = tuple(path for path in paths if path.endswith("/"))
    return files, directories


_ATX_HEADING = re.compile(r"^ {0,3}#{1,6}(?:[ \t]|$)")
_LIST_ITEM = re.compile(r"^ {0,3}(?:[-+*]|[0-9]{1,9}[.)])[ \t]")
_QUOTE_PREFIX = re.compile(r"^(?: {0,3}>[ \t]?)+")
_THEMATIC_BREAK = re.compile(r"^ {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$")


def _inline_blocks(text: str) -> list[str]:
    blocks: list[str] = []
    current: list[str] = []
    quote_depth = 0

    def flush() -> None:
        if current:
            blocks.append("".join(current))
            current.clear()

    for line in text.splitlines(keepends=True):
        content = line.rstrip("\r\n")
        quote = _QUOTE_PREFIX.match(content)
        if quote is not None:
            depth = quote[0].count(">")
            if depth != quote_depth:
                flush()
            quote_depth = depth
            content = content[quote.end() :]
        elif not current:
            quote_depth = 0
        if not content.strip():
            flush()
            blocks.append(line)
            quote_depth = 0
            continue
        heading = _ATX_HEADING.match(content)
        thematic = _THEMATIC_BREAK.match(content)
        if heading or thematic or _LIST_ITEM.match(content):
            flush()
            if quote is None:
                quote_depth = 0
        current.append(line)
        if heading or thematic:
            flush()
    flush()
    return blocks


def _code_spans_in(text: str) -> list[tuple[int, int, str]]:
    spans: list[tuple[int, int, str]] = []
    index = 0
    while index < len(text):
        char = text[index]
        if char == "\\" and text[index + 1 : index + 2] in {"\\", "`"}:
            index += 2
            continue
        if char != "`":
            index += 1
            continue
        end = _run_end(text, index)
        close = _closing_run(text, end, end - index)
        if close is None:
            index = end
            continue
        spans.append((index, close + (end - index), text[end:close]))
        index = close + (end - index)
    return spans


def _code_spans(text: str) -> list[tuple[int, int, str]]:
    spans: list[tuple[int, int, str]] = []
    offset = 0
    for block in _inline_blocks(text):
        spans.extend(
            (start + offset, end + offset, code) for start, end, code in _code_spans_in(block)
        )
        offset += len(block)
    return spans


def _run_end(text: str, start: int) -> int:
    end = start
    while end < len(text) and text[end] == "`":
        end += 1
    return end


def _closing_run(text: str, start: int, size: int) -> int | None:
    index = start
    while index < len(text):
        if text[index] != "`":
            index += 1
            continue
        end = _run_end(text, index)
        if end - index == size:
            return index
        index = end
    return None


def _without_code_spans(text: str) -> str:
    parts: list[str] = []
    last = 0
    for start, end, _ in _code_spans(text):
        parts.extend((text[last:start], " "))
        last = end
    parts.append(text[last:])
    return "".join(parts)


def _proof_problems(
    requirements: str, proof_intent: str, touchpoints: str, facts: RepoFacts | None
) -> list[str]:
    proofs = requirement_entries(proof_intent, nested_only=True)
    new_files, new_directories = _new_touchpoints(touchpoints)
    problems: list[str] = []
    for requirement, entry in requirement_entries(requirements, nested_only=True).items():
        stated = _lines(entry)
        if not all(stated.get(name) for name in CONTRACT_LINES) or _is_none(stated["Post"]):
            continue
        proof = _lines(proofs.get(requirement, ""))
        for name in ("Post", "On-violation"):
            if name == "On-violation" and name not in proof and _is_none(stated[name]):
                continue
            text = proof.get(name, "")
            if not text:
                problems.append(
                    f"blueprint: {requirement} Proof intent is missing the {name}: proof"
                )
                continue
            spans = _code_spans(text)
            tests = [
                match
                for _, _, code in spans
                if (match := _TEST_REFERENCE.fullmatch(code)) is not None
            ]
            if not tests and not any(_COMMAND_REFERENCE.match(code) for _, _, code in spans):
                problems.append(
                    f"blueprint: {requirement} Proof intent {name}: names no test file "
                    "under tests/ and no backticked command"
                )
            if facts is None:
                continue
            for test in tests:
                path = test[1]
                if (
                    path not in facts.files
                    and path not in new_files
                    and not _under_new_directory(path, new_directories)
                ):
                    problems.append(
                        f"blueprint: {requirement} Proof intent {name}: test file {test[0]} "
                        f"is not at merge base {facts.merge_base[:12]} and is not a new touchpoint"
                    )
    return problems


def _language_problems(contract: str) -> list[str]:
    text = _without_code_spans(contract)
    problems: list[str] = []
    for word, (bad, good) in CONTROLLED_LANGUAGE.items():
        if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", text, re.IGNORECASE):
            problems.append(f'blueprint: ## Contract uses "{word}". Bad: "{bad}" Good: "{good}"')
    return problems


def _open_question_problems(text: str) -> list[str]:
    if text == _NONE:
        return []
    first = next((line.strip() for line in text.splitlines() if line.strip()), "")
    return [f'blueprint: ### Open questions must be none; first open line: "{first}"']


_TOUCHPOINT_LINE = re.compile(r"^[-*][ \t]+(edit|new)[ \t]+`([^`\n]+)`[ \t]*$")
_BULLET = re.compile(r"^[-*][ \t]+")


def _shape_problem(path: str) -> str | None:
    directory = path.endswith("/")
    segments = path[:-1].split("/") if directory else path.split("/")
    if path.startswith("/") or any(segment in {"", ".", ".."} for segment in segments):
        return "path must be repository-relative with no empty, '.' or '..' segment"
    if directory and len(segments) < 2:
        return "a directory path needs at least two segments"
    return None


def _parent(path: str) -> str:
    parent, _, _ = path.rstrip("/").rpartition("/")
    return f"{parent}/" if parent else ""


def _exists(path: str, facts: RepoFacts) -> bool:
    return path in facts.files or path in facts.directories


def _under_new_directory(path: str, directories: tuple[str, ...]) -> bool:
    if _shape_problem(path) is not None:
        return False
    return any(path.startswith(directory) for directory in directories)


def _in_batch(path: str, batches: tuple[str, ...]) -> bool:
    for batch in batches:
        directory = batch.rstrip("/")
        if directory in {".", ""} or path.startswith(f"{directory}/"):
            return True
    return False


def _touchpoint_problems(touchpoints: str, facts: RepoFacts | None) -> list[str]:
    parsed: list[tuple[str, str, str]] = []
    problems: list[str] = []
    for raw in touchpoints.splitlines():
        line = raw.strip()
        if not line:
            continue
        found = _TOUCHPOINT_LINE.match(line)
        if found is None:
            problems.append(
                f'blueprint: touchpoint "{line}" must be edit or new, then one backticked path'
            )
            continue
        kind, path = found.group(1), found.group(2)
        shape = _shape_problem(path)
        if shape is not None:
            problems.append(f'blueprint: touchpoint "{line}": {shape}')
            continue
        parsed.append((line, kind, path))
    if facts is None:
        return problems
    new_directories = tuple(
        path for _, kind, path in parsed if kind == "new" and path.endswith("/")
    )
    for line, kind, path in parsed:
        if kind == "edit":
            if not _exists(path, facts):
                problems.append(
                    f'blueprint: touchpoint "{line}": edit path is not at merge base '
                    f"{facts.merge_base[:12]}; use new"
                )
            continue
        if (
            _exists(path, facts)
            or (not path.endswith("/") and f"{path}/" in facts.directories)
            or (path.endswith("/") and path.rstrip("/") in facts.files)
        ):
            problems.append(
                f'blueprint: touchpoint "{line}": new path already exists at merge base '
                f"{facts.merge_base[:12]}; use edit"
            )
            continue
        parent = _parent(path)
        if parent and parent not in facts.directories and parent not in new_directories:
            problems.append(
                f'blueprint: touchpoint "{line}": parent {parent} is not at merge base '
                "and is not a new directory touchpoint"
            )
            continue
        name = path.rsplit("/", 1)[-1]
        if (
            not path.endswith("/")
            and path.startswith("tests/")
            and fnmatchcase(name, "test_*.py")
            and facts.batch_directories is not None
            and not _in_batch(path, facts.batch_directories)
        ):
            problems.append(
                f'blueprint: touchpoint "{line}": new test file is under no directory that '
                "[verify.test-impacted].batches names"
            )
    return problems


def _dependents_problems(text: str, facts: RepoFacts | None) -> list[str]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if len(lines) == 1 and _is_none(_BULLET.sub("", lines[0])):
        return []
    if not lines:
        return ["blueprint: ### Dependents must be none or a list of backticked paths"]
    problems: list[str] = []
    paths: list[str] = []
    for line in lines:
        spans = _BACKTICKED.findall(line)
        prose = _BACKTICKED.sub("", _BULLET.sub("", line)).strip(" \t,;")
        if not spans or prose:
            problems.append(
                "blueprint: ### Dependents must be none or a list of backticked paths; "
                f'bad line: "{line}"'
            )
            continue
        paths.extend(spans)
    if facts is not None:
        problems.extend(
            f"blueprint: ### Dependents path {path} is not at merge base {facts.merge_base[:12]}"
            for path in dict.fromkeys(paths)
            if not _exists(path, facts)
        )
    return problems


def _touches_problems(work_items: Sequence[Record]) -> list[str]:
    items = sorted((read_work_item(record) for record in work_items), key=lambda i: i.subject)
    problems: list[str] = []
    patterns: dict[str, tuple[TouchPattern, ...]] = {}
    for item in items:
        if not item.touches:
            problems.append(f"work item {item.subject}: touches is empty")
        validation = validate_touches(item.record)
        problems.extend(
            f"work item {issue.task}: invalid touches {issue.declaration!r}: {issue.message}"
            for issue in validation.issues
        )
        patterns[item.id] = validation.patterns
    by_name = {name: item for item in items for name in (item.subject, item.id)}
    ordered = {item.id: _ancestors(item.id, by_name) for item in items}
    for left, right in combinations(items, 2):
        if right.id in ordered[left.id] or left.id in ordered[right.id]:
            continue
        witness = next(
            (
                found
                for first in patterns[left.id]
                for second in patterns[right.id]
                if (found := overlap(first, second)) is not None
            ),
            None,
        )
        if witness is not None:
            problems.append(
                f"work items {left.subject} and {right.subject}: touches overlap at "
                f"{witness!r} with no depends_on path between them"
            )
    return problems


def _ancestors(start: str, by_name: dict[str, WorkItem]) -> set[str]:
    by_id = {item.id: item for item in by_name.values()}
    seen: set[str] = set()
    pending = [start]
    while pending:
        for name in by_id[pending.pop()].depends_on:
            target = by_name.get(name)
            if target is not None and target.id not in seen:
                seen.add(target.id)
                pending.append(target.id)
    return seen
