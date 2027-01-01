from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort

from orchestra.canon.project import Project
from orchestra.conductor.verification.review.review_round import judge_review
from orchestra.conductor.verification.review.reviewer import (
    ReviewFormatError,
    parse_reviewer_output,
)

PHASE = "p1"
EFFORT = "e"
INTEGRATION = "integration:\n  interfaces: i\n  assumptions: a\n  invariants: v\n  conflicts: c\n"


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _commit(cwd: Path, relative: str, text: str, message: str) -> str:
    path = cwd / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    _git(cwd, "add", relative)
    _git(cwd, "commit", "-qm", message)
    return _git(cwd, "rev-parse", "HEAD")


def _finding(
    *,
    task: str = "task-a",
    requirement: str = "R1",
    observed: str = "still broken",
    locations: str | None = "other.py:1",
) -> str:
    location_line = f"    locations: {locations}\n" if locations is not None else ""
    return (
        f"  - task: {task}\n    kind: behavior-bug\n    expected: it works\n"
        f"    observed: {observed}\n    severity: major\n    blocking: true\n"
        f"    requirement: {requirement}\n    trigger: t\n    consequence: c\n"
        f"{location_line}"
    )


def _review(*findings: str) -> str:
    return "verdict: NEEDS_WORK\nfindings:\n" + "".join(findings) + INTEGRATION


def _record_fail(project: Project, revision: str, body: str) -> None:
    create(
        project,
        "tuner:check-run",
        f"{PHASE}-review",
        {
            "criterion_id": f"{PHASE}-review",
            "check": "review",
            "revision": revision,
            "result": "fail",
            "effort": EFFORT,
            "phase": PHASE,
            "method": "review",
            "signed_by": "",
        },
        body,
    )


def _repo(tmp_path: Path) -> tuple[Project, Path, str, str]:
    root = tmp_path / "repo"
    project = make_project(root)
    seed_effort(project, EFFORT, PHASE)
    _git(root, "branch", "-M", "main")
    reviewed = _commit(root, "a.py", "a\n", "reviewed")
    head = _commit(root, "repair.py", "repaired\n", "repair")
    return project, root, reviewed, head


def test_a_prior_review_with_an_unlocated_blocker_is_rejected(tmp_path: Path) -> None:
    project, root, reviewed, head = _repo(tmp_path)
    _record_fail(project, reviewed, _review(_finding(locations=None, observed="was broken")))

    with pytest.raises(ValueError, match="not canonical") as raised:
        judge_review(project, root, PHASE, head, _review(_finding(locations="other.py:1")))

    assert not isinstance(raised.value, ReviewFormatError)


def test_an_unopened_image_is_a_format_fault(tmp_path: Path) -> None:
    project, root, _reviewed, head = _repo(tmp_path)

    with pytest.raises(ReviewFormatError, match="must include every listed image"):
        judge_review(project, root, PHASE, head, _review(), images=["a.png"], opened_paths=[])


def test_a_late_finding_in_a_caller_of_repaired_code_blocks(tmp_path: Path) -> None:
    project, root, _, _ = _repo(tmp_path)
    _commit(root, "lib/shared.py", "def f():\n    return 1\n", "shared")
    _commit(root, "app/use.py", "from lib.shared import f\n\nVALUE = f()\n", "caller")
    reviewed = _git(root, "rev-parse", "HEAD")
    _record_fail(project, reviewed, _review(_finding(locations="lib/shared.py:2")))
    head = _commit(root, "lib/shared.py", "def f():\n    return None\n", "repair")

    text, follow_ups = judge_review(
        project,
        root,
        PHASE,
        head,
        _review(_finding(task="task-b", requirement="R2", locations="app/use.py:3")),
    )

    (finding,) = parse_reviewer_output(text)["findings"]
    assert finding.get("blocking") is True
    assert follow_ups == {}


def test_a_late_finding_outside_the_repair_and_its_callers_is_a_follow_up(tmp_path: Path) -> None:
    project, root, reviewed, head = _repo(tmp_path)
    _record_fail(project, reviewed, _review(_finding(locations="a.py:1")))

    text, follow_ups = judge_review(
        project,
        root,
        PHASE,
        head,
        _review(_finding(task="task-b", requirement="R2", locations="a.py:1")),
    )

    (finding,) = parse_reviewer_output(text)["findings"]
    assert finding.get("blocking") is False
    assert finding.get("follow_up") in follow_ups


@pytest.mark.parametrize(
    ("location", "delta_only", "blocks"),
    [("repair.py:1", True, True), ("a.py:1", True, False), ("a.py:1", False, True)],
)
def test_a_delta_review_blocks_only_on_the_changes_after_the_passing_review(
    tmp_path: Path, location: str, delta_only: bool, blocks: bool
) -> None:
    project, root, reviewed, head = _repo(tmp_path)

    text, follow_ups = judge_review(
        project,
        root,
        PHASE,
        head,
        _review(_finding(locations=location)),
        since=reviewed,
        delta_only=delta_only,
    )

    (finding,) = parse_reviewer_output(text)["findings"]
    assert finding.get("blocking") is blocks
    assert bool(follow_ups) is not blocks


@pytest.mark.parametrize(
    ("before", "after", "location"),
    [
        ("one\ntwo\nthree\n", "two\nthree\n", "f.py:1"),
        ("one\ntwo\nthree\n", "one\nthree\n", "f.py:1"),
        ("one\ntwo\nthree\n", "one\nthree\n", "f.py:2"),
    ],
    ids=["deleted-first-line", "line-before-deletion", "line-after-deletion"],
)
def test_a_finding_beside_a_deleted_line_blocks(
    tmp_path: Path, before: str, after: str, location: str
) -> None:
    project, root, _, _ = _repo(tmp_path)
    reviewed = _commit(root, "f.py", before, "reviewed")
    _record_fail(project, reviewed, _review(_finding(locations="a.py:1")))
    head = _commit(root, "f.py", after, "repair")

    text, _ = judge_review(
        project,
        root,
        PHASE,
        head,
        _review(_finding(task="task-b", requirement="R2", locations=location)),
    )

    (finding,) = parse_reviewer_output(text)["findings"]
    assert finding.get("blocking") is True
