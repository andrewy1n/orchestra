"""Version 2 blueprint rules: contract lines, proof lines, controlled language, open questions."""

from __future__ import annotations

import re
import shlex
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from fnmatch import fnmatchcase
from itertools import combinations

from orchestra.canon.sections import body_sections, body_subsections
from orchestra.canon.types import Record
from orchestra.score.planning.blueprint import parse_demonstrations, requirement_entries
from orchestra.score.planning.touches import (
    TouchPattern,
    overlap,
    pattern_for,
    validate_touches,
)
from orchestra.score.planning.work_item import WorkItem, read_work_item
from orchestra.tools.path_pattern import DEFAULT_TEST_PATHS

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
_ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


@dataclass(frozen=True)
class ProofForms:
    test_paths: tuple[str, ...] = DEFAULT_TEST_PATHS
    check_ids: frozenset[str] = frozenset()
    programs: frozenset[str] = frozenset()


@dataclass(frozen=True)
class RepoFacts:
    base: str
    merge_base: str
    files: frozenset[str]
    directories: frozenset[str]
    batch_directories: tuple[str, ...] | None
    config_problem: str | None = None
    proof_forms: ProofForms | None = None


def _shell_tokens(command: str) -> list[str] | None:
    lexer = shlex.shlex(command, posix=True, punctuation_chars="&")
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:
        return None


def _command_parts(command: str) -> list[list[str]] | None:
    tokens = _shell_tokens(command)
    if tokens is None:
        return None
    parts: list[list[str]] = [[]]
    for token in tokens:
        if token == "&&":
            parts.append([])
        else:
            parts[-1].append(token)
    return parts


def _part_program(part: Sequence[str]) -> str | None:
    index = 0
    while index < len(part) and _ASSIGNMENT.match(part[index]) is not None:
        index += 1
    if index >= len(part):
        return None
    word = part[index]
    if word == "cd":
        return None
    return word


def command_programs(command: str) -> tuple[str, ...]:
    parts = _command_parts(command)
    if parts is None:
        return ()
    return tuple(word for part in parts if (word := _part_program(part)) is not None)


def _command_program(command: str) -> str | None:
    programs = command_programs(command)
    return programs[0] if programs else None


def contract_rule_problems(
    body: str, facts: RepoFacts | None, work_items: Sequence[Record] = ()
) -> list[str]:
    """Problems for a blueprint body at version 2. Without `facts`, no path is looked up."""
    sections = body_sections(body)
    contract = sections.get("Contract", "")
    parts = body_subsections(contract)
    plan = body_subsections(sections.get("Implementation Plan", ""))
    touchpoints, touchpoint_problems = parse_touchpoints(plan.get("Touchpoints", ""))
    problems = _contract_line_problems(parts.get("Requirements", ""))
    if facts is not None and facts.proof_forms is not None:
        problems.extend(
            _proof_problems(
                parts.get("Requirements", ""),
                parts.get("Proof intent", ""),
                touchpoints,
                facts,
            )
        )
    if facts is not None and facts.proof_forms is None and facts.config_problem is not None:
        problems.insert(0, facts.config_problem)
    if facts is not None:
        _check_touchpoint_paths(touchpoints, facts, touchpoint_problems)
    problems.extend(touchpoint_problems)
    problems.extend(_demonstration_problems(contract, touchpoints, facts))
    if "Dependents" in plan:
        problems.extend(_dependents_problems(plan["Dependents"], facts))
    problems.extend(_touches_problems(work_items))
    problems.extend(_language_problems(contract))
    if "Open questions" in plan:
        problems.extend(_open_question_problems(plan["Open questions"]))
    return problems


def _demonstration_problems(
    contract: str, touchpoints: Sequence[tuple[str, str, str]], facts: RepoFacts | None
) -> list[str]:
    spec = parse_demonstrations(contract)
    if isinstance(spec, str):
        return [f"blueprint: {spec}"]
    if (
        spec is not None
        and facts is not None
        and spec.probe not in facts.files
        and not any(kind in {"new", "edit"} and path == spec.probe for _, kind, path in touchpoints)
    ):
        return [
            f"blueprint: ### Demonstrations Probe {spec.probe!r} must be in Touchpoints or at merge base"
        ]
    return []


def _marker_lines(entry: str) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in entry.splitlines():
        marker = _MARKER.match(line)
        if marker is not None:
            current = found.setdefault(marker.group(1), [])
            current.append(marker.group(2).strip())
            continue
        elif current is not None and line.startswith((" ", "\t")) and line.strip():
            previous = current[-1]
            continuation = line.strip()
            current[-1] = f"{previous}\n{continuation}" if previous else continuation
        else:
            current = None
    return found


def _lines(entry: str) -> dict[str, str]:
    return {name: values[0] for name, values in _marker_lines(entry).items()}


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
    for line in text.splitlines(keepends=True):
        spans.extend(
            (start + offset, end + offset, code) for start, end, code in _code_spans_in(line)
        )
        offset += len(line)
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


def _outside_code_spans(text: str) -> Iterator[str]:
    last = 0
    for start, end, _ in _code_spans(text):
        yield text[last:start]
        last = end
    yield text[last:]


def _proof_problems(
    requirements: str,
    proof_intent: str,
    touchpoints: Sequence[tuple[str, str, str]],
    facts: RepoFacts,
) -> list[str]:
    forms = facts.proof_forms
    if forms is None:
        return []
    proofs = requirement_entries(proof_intent, nested_only=True)
    new_paths = set(_valid_new_paths(touchpoints, facts))
    new_directories = tuple(path for path in new_paths if path.endswith("/"))
    problems: list[str] = []
    for requirement, entry in requirement_entries(requirements, nested_only=True).items():
        stated = _lines(entry)
        if not all(stated.get(name) for name in CONTRACT_LINES) or _is_none(stated["Post"]):
            continue
        proof = _marker_lines(proofs.get(requirement, ""))
        checked = [
            (marker, text)
            for marker in ("Post", "On-violation")
            if not (marker == "On-violation" and marker not in proof and _is_none(stated[marker]))
            for text in proof.get(marker, [""])
        ]
        for name, text in checked:
            if not text:
                problems.append(
                    f"blueprint: {requirement} Proof intent is missing the {name}: proof"
                )
                continue
            spans = _code_spans(text)
            tests: list[tuple[str, str]] = []
            accepted = False
            for _, _, code in spans:
                if code in forms.check_ids:
                    accepted = True
                    continue
                if (test := _proof_test_file(code, forms)) is not None:
                    accepted = True
                    tests.append(test)
                    continue
                program = _command_program(code)
                if program is not None and program in forms.programs:
                    accepted = True
            if not accepted:
                problems.append(_proof_refusal(requirement, name, spans, forms))
            for code, path in tests:
                if (
                    path not in facts.files
                    and path not in new_paths
                    and not _under_new_directory(path, new_directories)
                ):
                    problems.append(
                        f"blueprint: {requirement} Proof intent {name}: test file {code} "
                        f"is not at merge base {facts.merge_base[:12]} and is not a new touchpoint"
                    )
    return problems


def _proof_test_file(code: str, forms: ProofForms) -> tuple[str, str] | None:
    if any(char.isspace() for char in code):
        return None
    if "::" in code:
        path, _, node = code.partition("::")
        if not node:
            return None
    else:
        path = code
    if not path:
        return None
    literal = pattern_for(path)
    if not any(overlap(literal, pattern_for(pattern)) is not None for pattern in forms.test_paths):
        return None
    return code, path


def _proof_refusal(
    requirement: str,
    name: str,
    spans: Sequence[tuple[int, int, str]],
    forms: ProofForms,
) -> str:
    if spans:
        listed = ", ".join(f"`{code}`" for _, _, code in spans)
        subject = f"code spans {listed} match no proof form"
    else:
        subject = "the line has no code span"
    patterns = ", ".join(forms.test_paths)
    if forms.programs:
        programs = f"allowed programs: {', '.join(sorted(forms.programs))}"
    else:
        programs = "no check runs a command"
    return (
        f"blueprint: {requirement} Proof intent {name}: {subject}; "
        f"test path patterns: {patterns}; {programs}; "
        "a check ID from [checks] is also allowed"
    )


def _language_problems(contract: str) -> list[str]:
    parts = tuple(_outside_code_spans(contract))
    problems: list[str] = []
    for word, (bad, good) in CONTROLLED_LANGUAGE.items():
        pattern = re.compile(rf"(?<!\w){re.escape(word)}(?!\w)", re.IGNORECASE)
        if any(pattern.search(part) for part in parts):
            problems.append(f'blueprint: ## Contract uses "{word}". Bad: "{bad}" Good: "{good}"')
    return problems


def _open_question_problems(text: str) -> list[str]:
    if text == _NONE:
        return []
    first = next((line.strip() for line in text.splitlines() if line.strip()), "")
    return [f'blueprint: ### Open questions must be none; first open line: "{first}"']


_TOUCHPOINT_LINE = re.compile(r"^[-*][ \t]+(edit|new)[ \t]+`([^`\n]+)`[ \t]*$")
_BULLET = re.compile(r"^[-*][ \t]+")


def _shape_problem(path: str, kind: str = "new") -> str | None:
    if "\x00" in path:
        return "NUL is not supported"
    directory = path.endswith("/")
    segments = path[:-1].split("/") if directory else path.split("/")
    if path.startswith("/") or any(segment in {"", ".", ".."} for segment in segments):
        return "path must be repository-relative with no empty, '.' or '..' segment"
    if kind == "edit" and directory and len(segments) < 2:
        return "an edit directory path needs at least two segments"
    return None


def _parent(path: str) -> str:
    parent, _, _ = path.rstrip("/").rpartition("/")
    return f"{parent}/" if parent else ""


def _exists(path: str, facts: RepoFacts) -> bool:
    return path in facts.files or path in facts.directories


def _present(path: str, facts: RepoFacts) -> bool:
    return (
        _exists(path, facts)
        or (not path.endswith("/") and f"{path}/" in facts.directories)
        or (path.endswith("/") and path.rstrip("/") in facts.files)
    )


def _valid_new_paths(parsed: Sequence[tuple[str, str, str]], facts: RepoFacts) -> frozenset[str]:
    valid: set[str] = set()
    for path in sorted(
        (path for _, kind, path in parsed if kind == "new"),
        key=lambda path: path.rstrip("/").count("/"),
    ):
        parent = _parent(path)
        if _present(path, facts):
            continue
        if not parent or parent in facts.directories or parent in valid:
            valid.add(path)
    return frozenset(valid)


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


def parse_touchpoints(touchpoints: str) -> tuple[list[tuple[str, str, str]], list[str]]:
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
        shape = _shape_problem(path, kind)
        if shape is not None:
            problems.append(f'blueprint: touchpoint "{line}": {shape}')
            continue
        parsed.append((line, kind, path))
    return parsed, problems


def _check_touchpoint_paths(
    parsed: Sequence[tuple[str, str, str]], facts: RepoFacts, problems: list[str]
) -> None:
    new_directories = tuple(
        path for _, kind, path in parsed if kind == "new" and path.endswith("/")
    )
    for line, kind, path in parsed:
        if kind == "edit":
            if not _exists(path, facts) and f"{path}/" not in facts.directories:
                problems.append(
                    f'blueprint: touchpoint "{line}": edit path is not at merge base '
                    f"{facts.merge_base[:12]}; use new"
                )
            continue
        if _present(path, facts):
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
            path.endswith("/")
            or not path.startswith("tests/")
            or not fnmatchcase(name, "test_*.py")
        ):
            continue
        if facts.batch_directories is None:
            if (
                facts.proof_forms is not None
                and facts.config_problem is not None
                and facts.config_problem not in problems
            ):
                problems.insert(0, facts.config_problem)
            continue
        if not _in_batch(path, facts.batch_directories):
            problems.append(
                f'blueprint: touchpoint "{line}": new test file is under no directory that '
                "[verify.test-impacted].batches names"
            )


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
            if not _exists(path, facts) and f"{path.rstrip('/')}/" not in facts.directories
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
