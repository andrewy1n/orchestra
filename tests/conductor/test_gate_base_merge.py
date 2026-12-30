"""The descent term keeps a review valid across a clean merge of the Landing base."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import git, make_git_repo

from orchestra.conductor.landing import gate
from orchestra.conductor.landing.landing import LandingPlace


def _commit(repo: Path, path: str, text: str, message: str) -> None:
    (repo / path).write_text(text)
    assert git(repo, "add", path).returncode == 0
    assert git(repo, "commit", "-qm", message).returncode == 0


def _rev(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").stdout.strip()


@pytest.fixture
def repo() -> Path:
    root = make_git_repo()
    git(root, "branch", "-M", "main")
    _commit(root, "shared.txt", "one\n", "shared")
    _commit(root, "conflict.txt", "start\n", "conflict")
    git(root, "switch", "-qc", "phase")
    _commit(root, "phase.txt", "phase\n", "phase work")
    return root


def _advance_base(repo: Path, path: str, text: str) -> None:
    git(repo, "switch", "-q", "main")
    _commit(repo, path, text, f"base {path}")
    git(repo, "switch", "-q", "phase")


def test_clean_base_merge_keeps_review_valid(repo: Path) -> None:
    reviewed = _rev(repo)
    _advance_base(repo, "shared.txt", "two\n")
    assert git(repo, "merge", "-q", "--no-ff", "-m", "merge main", "main").returncode == 0

    term = gate._descent_term(repo, reviewed, base="main")

    assert term.holds, term.detail


def test_clean_base_merge_with_canon_change_keeps_review_valid(repo: Path) -> None:
    reviewed = _rev(repo)
    _advance_base(repo, "shared.txt", "two\n")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge main", "main")
    (repo / ".canon").mkdir()
    _commit(repo, ".canon/log.jsonl", "{}\n", "canon")

    assert gate._descent_term(repo, reviewed, base="main").holds


def test_phase_edit_after_base_merge_requires_review(repo: Path) -> None:
    reviewed = _rev(repo)
    _advance_base(repo, "shared.txt", "two\n")
    git(repo, "merge", "-q", "--no-ff", "-m", "merge main", "main")
    _commit(repo, "phase.txt", "edited\n", "phase edit")

    term = gate._descent_term(repo, reviewed, base="main")

    assert not term.holds
    assert "phase.txt" in term.detail
    assert "shared.txt" not in term.detail


def test_phase_edit_without_merge_requires_review(repo: Path) -> None:
    reviewed = _rev(repo)
    _commit(repo, "phase.txt", "edited\n", "phase edit")

    term = gate._descent_term(repo, reviewed, base="main")

    assert not term.holds
    assert "phase.txt" in term.detail


def test_conflict_resolution_requires_review(repo: Path) -> None:
    _commit(repo, "conflict.txt", "phase side\n", "phase conflict")
    reviewed = _rev(repo)
    _advance_base(repo, "conflict.txt", "base side\n")
    assert git(repo, "merge", "-q", "main").returncode != 0
    (repo / "conflict.txt").write_text("resolved\n")
    git(repo, "add", "conflict.txt")
    assert git(repo, "commit", "-qm", "merge main").returncode == 0

    term = gate._descent_term(repo, reviewed, base="main")

    assert not term.holds
    assert "conflict.txt" in term.detail


def test_reverting_a_reviewed_phase_change_after_base_merge_requires_review(repo: Path) -> None:
    _commit(repo, "shared.txt", "phase edit\n", "phase touches shared")
    reviewed = _rev(repo)
    _advance_base(repo, "other.txt", "base\n")
    assert git(repo, "merge", "-q", "--no-ff", "-m", "merge main", "main").returncode == 0
    _commit(repo, "shared.txt", "one\n", "revert reviewed change")

    term = gate._descent_term(repo, reviewed, base="main")

    assert not term.holds
    assert "shared.txt" in term.detail


def test_missing_base_ref_reports_the_git_failure(repo: Path) -> None:
    reviewed = _rev(repo)
    _commit(repo, "phase.txt", "edited\n", "phase edit")

    with pytest.raises(gate.DescentReadError, match="merge-base") as caught:
        gate._descent_term(repo, reviewed, base="no-such-base")

    assert "paths changed after review" not in str(caught.value)


def test_failing_descent_git_read_raises_the_git_error(repo: Path) -> None:
    unknown = "f" * 40

    with pytest.raises(gate.DescentReadError) as caught:
        gate._descent_term(repo, unknown, base="main")

    message = str(caught.value)
    assert "merge-base" in message
    assert "is-ancestor" in message
    assert unknown in message or "not a valid" in message.lower()


def test_sign_off_covers_raises_when_descent_git_read_fails(repo: Path) -> None:
    signed = _rev(repo)
    _commit(repo, "phase.txt", "edited\n", "phase edit")
    head = _rev(repo)
    place = LandingPlace(repo, repo, "phase", "no-such-base")

    with pytest.raises(gate.DescentReadError, match="merge-base"):
        gate.sign_off_covers(place, head)(signed)


def test_detail_names_the_base_ref(repo: Path) -> None:
    reviewed = _rev(repo)
    _commit(repo, "phase.txt", "edited\n", "phase edit")

    term = gate._descent_term(repo, reviewed, base="main")

    assert "base main" in term.detail
