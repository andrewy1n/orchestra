"""Version 2 blueprint rules: contract lines, proof lines, controlled language, open questions."""

from __future__ import annotations

import re
from dataclasses import dataclass

from orchestra.canon.sections import body_sections, body_subsections
from orchestra.score.planning.blueprint import requirement_entries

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
_CODE_SPAN = re.compile(r"```.*?```|`[^`\n]*`", re.DOTALL)
_BACKTICKED = re.compile(r"`([^`\n]+)`")
_TEST_FILE = re.compile(r"(?<![\w/.-])(tests/[\w./-]+?\.py)(?:::[\w:\[\].-]+)?")
_NEW_TOUCHPOINT = re.compile(r"^[ \t]*[-*][ \t]+new[ \t]+`([^`\n]+)`", re.MULTILINE)


@dataclass(frozen=True)
class RepoFacts:
    base: str
    merge_base: str
    files: frozenset[str]
    directories: frozenset[str]
    batch_directories: tuple[str, ...]


def contract_rule_problems(body: str, facts: RepoFacts | None) -> list[str]:
    """Problems for a blueprint body at version 2. Without `facts`, test files are not looked up."""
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
    problems.extend(_language_problems(contract))
    problems.extend(_open_question_problems(plan.get("Open questions", "")))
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
    for requirement, entry in requirement_entries(requirements).items():
        lines = _lines(entry)
        for name in CONTRACT_LINES:
            if not lines.get(name):
                problems.append(f"blueprint: {requirement} is missing the {name}: line")
        if _is_none(lines.get("Post", "")):
            problems.append(f"blueprint: {requirement} has Post: none; state a postcondition")
    return problems


def _new_touchpoints(touchpoints: str) -> tuple[frozenset[str], tuple[str, ...]]:
    paths = [path.strip() for path in _NEW_TOUCHPOINT.findall(touchpoints)]
    files = frozenset(path for path in paths if not path.endswith("/"))
    directories = tuple(path for path in paths if path.endswith("/"))
    return files, directories


def _test_files(text: str) -> list[str]:
    outside = _BACKTICKED.sub(
        lambda found: found.group(0) if " " not in found.group(1).strip() else " ", text
    )
    return list(dict.fromkeys(_TEST_FILE.findall(outside)))


def _has_command(text: str) -> bool:
    return any(" " in span.strip() for span in _BACKTICKED.findall(text))


def _proof_problems(
    requirements: str, proof_intent: str, touchpoints: str, facts: RepoFacts | None
) -> list[str]:
    proofs = requirement_entries(proof_intent)
    new_files, new_directories = _new_touchpoints(touchpoints)
    problems: list[str] = []
    for requirement, entry in requirement_entries(requirements).items():
        stated = _lines(entry)
        if not all(stated.get(name) for name in CONTRACT_LINES) or _is_none(stated["Post"]):
            continue
        proof = _lines(proofs.get(requirement, ""))
        needed = ["Post"] if _is_none(stated["On-violation"]) else ["Post", "On-violation"]
        for name in needed:
            text = proof.get(name, "")
            if not text:
                problems.append(
                    f"blueprint: {requirement} Proof intent is missing the {name}: proof"
                )
                continue
            files = _test_files(text)
            if not files and not _has_command(text):
                problems.append(
                    f"blueprint: {requirement} Proof intent {name}: names no test file "
                    "under tests/ and no backticked command"
                )
            if facts is None:
                continue
            for path in files:
                if (
                    path not in facts.files
                    and path not in new_files
                    and not path.startswith(new_directories)
                ):
                    problems.append(
                        f"blueprint: {requirement} Proof intent {name}: test file {path} "
                        f"is not at merge base {facts.merge_base[:12]} and is not a new touchpoint"
                    )
    return problems


def _language_problems(contract: str) -> list[str]:
    text = _CODE_SPAN.sub(" ", contract)
    problems: list[str] = []
    for word, (bad, good) in CONTROLLED_LANGUAGE.items():
        if re.search(rf"(?<![\w/]){re.escape(word)}(?![\w/])", text, re.IGNORECASE):
            problems.append(f'blueprint: ## Contract uses "{word}". Bad: "{bad}" Good: "{good}"')
    return problems


def _open_question_problems(text: str) -> list[str]:
    if not text or text == _NONE:
        return []
    first = next(line.strip() for line in text.splitlines() if line.strip())
    return [f'blueprint: ### Open questions must be none; first open line: "{first}"']
