"""Test deletions the phase plan or Canon requirements explicitly require.

Canon stores those requirements as Contract prose, not as structured deletion
records. A deletion is recognized only from that prose, and only with the
wording below.

A file deletion is exempt only when the file is gone at head and one Contract
or Implementation Plan sentence says that path is deleted, removed, or absent.
The sentence must not negate the deletion.

A root-test move is exempt only when one sentence says every `test_*.py` file
in `tests/` root is moved, that same sentence names each destination as a
backticked `tests/<dir>/`, and the same file name and test name exist under one
of those destinations at head.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from pathlib import Path, PurePosixPath

from orchestra.canon.payload_view import payload_field_equals
from orchestra.canon.sections import body_sections
from orchestra.canon.workspace import Access, Workspace
from orchestra.tools import Git
from orchestra.tuner.meta.runner import parse_source
from orchestra.tuner.meta.testdefs import collect_tests

_PATH = re.compile(r"`(tests/[^`\s]+\.py)`")
_DEST = re.compile(r"`(tests/[^`\s]+/)`")
_AFFIRM_DELETE = re.compile(r"\b(?:is|are)\s+(?:deleted|removed|absent)\b", re.IGNORECASE)
_NEGATE_DELETE = re.compile(
    r"\b(?:not|never|cannot|can't)\b.{0,40}\b(?:deleted|delete|removed|absent)\b",
    re.IGNORECASE,
)


def plan_text(root: Path, phase: str) -> str:
    """Return the active blueprint contract and implementation plan for ``phase``."""
    if not phase:
        return ""
    project = Workspace.resolve(root, access=Access.READ).open()
    matches = [
        record
        for record in project.list("score:blueprint")
        if record["lifecycle_state"] == "active" and payload_field_equals(record, "phase", phase)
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
    deleted_files: Collection[str],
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
        if path in removed_files and path in deleted_files:
            required.append(item)
            continue
        if destinations and _root_test_file(path) and _moved(path, name, destinations, head_tests):
            required.append(item)
    return tuple(required)


def head_test_names(root: Path, revision: str, destinations: Sequence[str]) -> dict[str, set[str]]:
    """Map each destination test file at ``revision`` to the test names it defines."""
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
    """Return destination directories named by the root-test move sentence."""
    destinations: list[str] = []
    for sentence in _sentences(plan):
        if not _move_sentence(sentence):
            continue
        for match in _DEST.findall(sentence):
            if match != "tests/" and match not in destinations:
                destinations.append(match)
    return tuple(destinations)


def _deleted_files(plan: str) -> set[str]:
    found: set[str] = set()
    for sentence in _sentences(plan):
        if _AFFIRM_DELETE.search(sentence) is None or _NEGATE_DELETE.search(sentence):
            continue
        found.update(_PATH.findall(sentence))
    return found


def _move_sentence(sentence: str) -> bool:
    return "moved" in sentence and "`tests/` root" in sentence and "`test_*.py`" in sentence


def _sentences(plan: str) -> tuple[str, ...]:
    return tuple(part for part in re.split(r"(?<=[.;])\s+", plan) if part.strip())


def _root_test_file(path: str) -> bool:
    pure = PurePosixPath(path)
    return (
        pure.parent.as_posix() == "tests" and pure.name.startswith("test_") and path.endswith(".py")
    )


def _moved(
    path: str,
    name: str,
    destinations: Sequence[str],
    head_tests: dict[str, set[str]],
) -> bool:
    if not name:
        return False
    basename = PurePosixPath(path).name
    return any(
        name in head_tests.get(f"{destination}{basename}", ()) for destination in destinations
    )
