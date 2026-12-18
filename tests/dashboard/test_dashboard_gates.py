"""Tests for dashboard Landing git state (R5, R10, R11)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from conductor_support import phase_model
from conftest import REPO_ROOT, git, make_git_repo

sys.path.insert(0, str(REPO_ROOT))
from orchestra.tools import Absent, Merged, ReadFailed, Unmerged
from orchestra.views.read.landing import phase_landing

LANDING_BODY = """\
## Approach

Ship the phase.

## Landing

- Branch: `phase/human-gates`
- Worktree: `/tmp/example--human-gates`
- Base: `main`
"""

NO_LANDING_BODY = """\
## Approach

Ship the phase.
"""

DEFAULT_BRANCH_BODY = """\
## Landing

- Base: `main`
- Close actions: merge into main.
"""


def _scratch_main() -> Path:
    root = make_git_repo()
    git(root, "branch", "-M", "main")
    return root


def _write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def test_phase_landing_reports_branch_ahead_and_not_merged():
    root = _scratch_main()
    git(root, "checkout", "-qb", "phase/human-gates")
    _write(root, "a.txt", "one\n")
    git(root, "add", "a.txt")
    git(root, "commit", "-qm", "ahead-1")
    _write(root, "a.txt", "two\n")
    git(root, "add", "a.txt")
    git(root, "commit", "-qm", "ahead-2")
    git(root, "checkout", "-q", "main")

    result = phase_landing(root, phase_model("human-gates", LANDING_BODY))
    assert result is not None
    assert result.branch == "phase/human-gates"
    assert result.state == Unmerged(
        head=git(root, "rev-parse", "phase/human-gates").stdout.strip(), ahead=2
    )
    assert (result.exists, result.ahead, result.merged) == (True, 2, False)


def test_phase_landing_reports_merged():
    root = _scratch_main()
    git(root, "checkout", "-qb", "phase/human-gates")
    _write(root, "m.txt", "merged\n")
    git(root, "add", "m.txt")
    git(root, "commit", "-qm", "feature")
    git(root, "checkout", "-q", "main")
    git(root, "merge", "-q", "--no-ff", "phase/human-gates", "-m", "merge landing")

    result = phase_landing(root, phase_model("human-gates", LANDING_BODY))
    assert result is not None
    assert result.state == Merged(head=git(root, "rev-parse", "phase/human-gates").stdout.strip())
    assert (result.exists, result.ahead, result.merged) == (True, 0, True)


def test_phase_landing_reports_merged_when_tip_is_patch_equivalent():
    """Tip not an ancestor of main, but every tip commit is already on main (cherry -)."""
    root = _scratch_main()
    git(root, "checkout", "-qb", "phase/human-gates")
    _write(root, "m.txt", "feature\n")
    git(root, "add", "m.txt")
    git(root, "commit", "-qm", "feature")
    feature = git(root, "rev-parse", "HEAD").stdout.strip()
    git(root, "checkout", "-q", "main")
    # Divergent commit on main so cherry-pick cannot fast-forward to the tip SHA.
    _write(root, "other.txt", "main-only\n")
    git(root, "add", "other.txt")
    git(root, "commit", "-qm", "main-diverges")
    assert git(root, "cherry-pick", feature).returncode == 0
    # Drift the tip with an extra commit whose patch is also applied on main.
    git(root, "checkout", "-q", "phase/human-gates")
    _write(root, "extra.txt", "extra\n")
    git(root, "add", "extra.txt")
    git(root, "commit", "-qm", "extra-on-tip")
    extra = git(root, "rev-parse", "HEAD").stdout.strip()
    git(root, "checkout", "-q", "main")
    assert git(root, "cherry-pick", extra).returncode == 0
    # Tip is not an ancestor; without cherry-equivalence this would stay unmerged.
    ancestor = git(root, "merge-base", "--is-ancestor", "phase/human-gates", "main")
    assert ancestor.returncode == 1

    result = phase_landing(root, phase_model("human-gates", LANDING_BODY))
    assert result is not None
    assert result.state == Merged(head=git(root, "rev-parse", "phase/human-gates").stdout.strip())
    assert (result.exists, result.ahead, result.merged) == (True, 0, True)


def test_phase_landing_no_landing_heading_returns_none():
    root = _scratch_main()
    assert phase_landing(root, phase_model("human-gates", NO_LANDING_BODY)) is None


def test_phase_landing_missing_branch_exists_false():
    root = _scratch_main()
    result = phase_landing(root, phase_model("human-gates", LANDING_BODY))
    assert result is not None
    assert result.branch == "phase/human-gates"
    assert result.state == Absent()
    assert (result.exists, result.merged, result.read_failure) == (False, False, None)


def test_phase_landing_defaults_branch_to_phase_subject():
    root = _scratch_main()
    result = phase_landing(root, phase_model("human-gates", DEFAULT_BRANCH_BODY))
    assert result is not None
    assert result.branch == "phase/human-gates"
    assert result.state == Absent()
    assert (result.exists, result.merged, result.read_failure) == (False, False, None)


def test_phase_landing_outside_a_repository_carries_read_failed(tmp_path):
    result = phase_landing(tmp_path, phase_model("human-gates", LANDING_BODY))
    assert result is not None
    assert isinstance(result.state, ReadFailed)
    assert result.read_failure == result.state.reason
    assert (result.exists, result.merged) == (False, False)


def test_phase_landing_no_git_carries_read_failed(tmp_path, monkeypatch):
    root = _scratch_main()
    empty = tmp_path / "empty-bin"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    result = phase_landing(root, phase_model("human-gates", LANDING_BODY))
    assert result is not None
    assert isinstance(result.state, ReadFailed)


def test_phase_landing_git_timeout_carries_read_failed(monkeypatch):
    root = _scratch_main()
    git(root, "checkout", "-qb", "phase/human-gates")
    git(root, "checkout", "-q", "main")

    real = subprocess.run

    def flaky(cmd, **kwargs):
        if isinstance(cmd, (list, tuple)) and "cherry" in cmd:
            raise subprocess.TimeoutExpired(cmd=cmd, timeout=2)
        return real(cmd, **kwargs)

    monkeypatch.setattr(subprocess, "run", flaky)
    result = phase_landing(root, phase_model("human-gates", LANDING_BODY))
    assert result is not None
    assert isinstance(result.state, ReadFailed)


def test_phase_landing_readonly_unchanged():
    root = _scratch_main()
    store = root / ".canon"
    store.mkdir()
    (store / "marker.txt").write_text("untouched\n")

    git(root, "checkout", "-qb", "phase/human-gates")
    _write(root, "r.txt", "x\n")
    git(root, "add", "r.txt")
    git(root, "commit", "-qm", "readonly-feature")
    git(root, "checkout", "-q", "main")

    before_status = git(root, "status", "--porcelain").stdout
    before_head = git(root, "rev-parse", "HEAD").stdout
    before_store = {p.relative_to(store): p.read_bytes() for p in store.rglob("*") if p.is_file()}

    result = phase_landing(root, phase_model("human-gates", LANDING_BODY))
    assert result is not None and result.exists

    assert git(root, "status", "--porcelain").stdout == before_status
    assert git(root, "rev-parse", "HEAD").stdout == before_head
    after_store = {p.relative_to(store): p.read_bytes() for p in store.rglob("*") if p.is_file()}
    assert after_store == before_store
    assert not any(name.endswith(".lock") for name in os.listdir(root / ".git"))


def test_phase_landing_readonly_missing_branch_leaves_repo():
    root = _scratch_main()
    store = root / ".canon"
    store.mkdir()
    (store / "keep").write_text("1\n")
    before_status = git(root, "status", "--porcelain").stdout
    before_files = sorted(p.relative_to(store).as_posix() for p in store.rglob("*"))

    result = phase_landing(root, phase_model("human-gates", LANDING_BODY))
    assert result is not None
    assert result.state == Absent()

    assert git(root, "status", "--porcelain").stdout == before_status
    assert sorted(p.relative_to(store).as_posix() for p in store.rglob("*")) == before_files
