"""Test deletions the phase plan or Canon requirements explicitly require."""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from orchestra.canon.sections import body_sections
from orchestra.canon.workspace import Access, Workspace
from orchestra.tools import Git
from orchestra.tuner.meta.runner import parse_source

_PATH = re.compile(r"`(tests/[^`\s]+\.py)`")
_DEST = re.compile(r"`(tests/[^`\s]+/)`")
_DELETE = re.compile(r"\b(?:deleted|delete|removed|absent)\b", re.IGNORECASE)


def plan_text(root: Path, phase: str) -> str:
    """Return the active blueprint contract and implementation plan for ``phase``."""
    if not phase:
        return ""
    project = Workspace.resolve(root, access=Access.READ).open()
    matches = [
        record
        for record in project.list("score:blueprint")
        if record["lifecycle_state"] == "active" and record["payload"].get("phase") == phase
    ]
    if not matches:
        raise ValueError(f"meta-test-churn cannot read the plan for phase {phase!r}: no blueprint")
    record = max(matches, key=lambda item: (item["recorded_at"], item["id"]))
    body = record.get("body")
    if not isinstance(body, str) or not body.strip():
        raise ValueError(f"meta-test-churn plan for phase {phase!r} has no body")
    sections = body_sections(body)
    contract = sections.get("Contract", "")
    implementation = sections.get("Implementation Plan", "")
    if not contract.strip():
        raise ValueError(f"meta-test-churn plan for phase {phase!r} has no Contract")
    return f"{contract}\n{implementation}"


def required_deletions(
    deleted: Sequence[str],
    plan: str,
    *,
    head_tests: dict[str, set[str]],
) -> tuple[str, ...]:
    """Return the deleted test ids the plan requires."""
    if not plan.strip():
        return ()
    removed_files = _deleted_files(plan)
    destinations = move_destinations(plan)
    required: list[str] = []
    for item in deleted:
        path, _, name = item.partition("::")
        if path in removed_files:
            required.append(item)
            continue
        if destinations and _root_test_file(path) and _moved_name(name, destinations, head_tests):
            required.append(item)
    return tuple(required)


def head_test_names(root: Path, revision: str, destinations: Sequence[str]) -> dict[str, set[str]]:
    """Map each destination test file at ``revision`` to the test names it defines."""
    from orchestra.tuner.meta.churn import collect_tests

    git = Git(root)
    listed = git.text("ls-tree", "-r", "--name-only", revision)
    found: dict[str, set[str]] = {}
    prefixes = tuple(destinations)
    for path in listed.splitlines():
        if not path.endswith(".py") or not any(path.startswith(prefix) for prefix in prefixes):
            continue
        found[path] = set(collect_tests(parse_source(git.show_text(revision, path))))
    return found


def move_destinations(plan: str) -> tuple[str, ...]:
    if "moved" not in plan or "`tests/` root" not in plan or "`test_*.py`" not in plan:
        return ()
    destinations: list[str] = []
    for match in _DEST.findall(plan):
        if match != "tests/" and match not in destinations:
            destinations.append(match)
    return tuple(destinations)


def _deleted_files(plan: str) -> set[str]:
    found: set[str] = set()
    for sentence in re.split(r"(?<=[.;])\s+", plan):
        if _DELETE.search(sentence) is None:
            continue
        found.update(_PATH.findall(sentence))
    return found


def _root_test_file(path: str) -> bool:
    pure = PurePosixPath(path)
    return (
        pure.parent.as_posix() == "tests" and pure.name.startswith("test_") and path.endswith(".py")
    )


def _moved_name(name: str, destinations: Sequence[str], head_tests: dict[str, set[str]]) -> bool:
    if not name:
        return False
    return any(
        name in names and any(path.startswith(prefix) for prefix in destinations)
        for path, names in head_tests.items()
    )
