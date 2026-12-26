from __future__ import annotations

from pathlib import Path

import pytest
from deliver_run_support import FakeRunner
from deliver_support import PHASE, git

from orchestra.conductor.landing.landing import update_milestone_branch
from orchestra.conductor.phases.progress.close import pending_close
from orchestra.stage.deliver import preflight
from orchestra.stage.ingest import Ingested
from orchestra.tools import Git
from tests.deliver.test_merge_loop_ci import (
    MILESTONE,
    behave,
    drive,
    evidence,
    evidence_source,
    milestone_repository,
)


def advance(repo: Path, branch: str, message: str) -> str:
    tree = git(repo, "rev-parse", f"{branch}^{{tree}}")
    commit = git(
        repo,
        "-c",
        "user.name=Test",
        "-c",
        "user.email=test@example.com",
        "commit-tree",
        tree,
        "-p",
        branch,
        "-m",
        message,
    )
    git(repo, "update-ref", f"refs/heads/{branch}", commit)
    return commit


def tip(repo: Path, branch: str) -> str | None:
    return Git(repo).branch_tip(branch)


@pytest.fixture
def world(tmp_path: Path) -> tuple[Path, Path]:
    _, repo, pull = milestone_repository(tmp_path, local=True)
    assert pull.remote is not None
    return repo, pull.remote


def test_a_behind_branch_fast_forwards(world: tuple[Path, Path]) -> None:
    repo, origin = world
    remote_tip = advance(origin, MILESTONE, "remote work")
    assert update_milestone_branch(repo, MILESTONE) is None
    assert tip(repo, MILESTONE) == remote_tip


def test_a_missing_local_branch_is_created(world: tuple[Path, Path]) -> None:
    repo, origin = world
    git(repo, "branch", "-D", MILESTONE)
    assert update_milestone_branch(repo, MILESTONE) is None
    assert tip(repo, MILESTONE) == tip(origin, MILESTONE)


def test_a_current_branch_stays(world: tuple[Path, Path]) -> None:
    repo, origin = world
    assert update_milestone_branch(repo, MILESTONE) is None
    assert tip(repo, MILESTONE) == tip(origin, MILESTONE)


def test_a_branch_with_local_commits_is_never_reset(world: tuple[Path, Path]) -> None:
    repo, origin = world
    advance(origin, MILESTONE, "remote work")
    local = advance(repo, MILESTONE, "local work")
    problem = update_milestone_branch(repo, MILESTONE)
    assert problem is not None
    assert MILESTONE in problem
    assert "rejected" in problem
    assert tip(repo, MILESTONE) == local


def test_a_local_branch_that_is_ahead_of_origin_stays(world: tuple[Path, Path]) -> None:
    repo, _ = world
    local = advance(repo, MILESTONE, "local work")
    problem = update_milestone_branch(repo, MILESTONE)
    assert problem is not None
    assert MILESTONE in problem
    assert tip(repo, MILESTONE) == local


def test_a_checked_out_branch_is_refused(world: tuple[Path, Path], tmp_path: Path) -> None:
    repo, origin = world
    git(repo, "worktree", "add", "-q", str(tmp_path / "other"), MILESTONE)
    before = tip(repo, MILESTONE)
    advance(origin, MILESTONE, "remote work")
    problem = update_milestone_branch(repo, MILESTONE)
    assert problem is not None
    assert MILESTONE in problem
    assert "checked out" in problem or "refusing" in problem
    assert tip(repo, MILESTONE) == before


def test_a_branch_missing_on_origin_is_refused(world: tuple[Path, Path]) -> None:
    repo, origin = world
    git(origin, "update-ref", "-d", f"refs/heads/{MILESTONE}")
    before = tip(repo, MILESTONE)
    problem = update_milestone_branch(repo, MILESTONE)
    assert problem is not None
    assert MILESTONE in problem
    assert tip(repo, MILESTONE) == before


def test_another_branch_name_is_not_touched(world: tuple[Path, Path]) -> None:
    repo, origin = world
    advance(origin, "main", "remote work")
    before = tip(repo, "main")
    assert update_milestone_branch(repo, "main") is None
    assert update_milestone_branch(repo, "milestones/launch") is None
    assert tip(repo, "main") == before


@pytest.mark.parametrize("state", ["behind", "missing"])
def test_the_build_starts_from_the_current_origin_branch(tmp_path: Path, state: str) -> None:
    project, repo, pull = milestone_repository(tmp_path, local=state == "behind")
    assert pull.remote is not None
    remote_tip = advance(pull.remote, MILESTONE, "remote work")
    ready = preflight.prepare(project, repo, PHASE)
    assert tip(repo, MILESTONE) == remote_tip
    assert git(ready.place.worktree, "rev-parse", "HEAD") == remote_tip


@pytest.mark.parametrize("state", ["ahead", "checked-out", "absent-on-origin"])
def test_the_build_is_refused_before_a_phase_branch_exists(tmp_path: Path, state: str) -> None:
    project, repo, pull = milestone_repository(tmp_path, local=True)
    assert pull.remote is not None
    if state == "ahead":
        advance(repo, MILESTONE, "local work")
    elif state == "checked-out":
        git(repo, "worktree", "add", "-q", str(tmp_path / "other"), MILESTONE)
        advance(pull.remote, MILESTONE, "remote work")
    else:
        git(pull.remote, "update-ref", "-d", f"refs/heads/{MILESTONE}")
    before = tip(repo, MILESTONE)
    with pytest.raises(preflight.Refused, match=MILESTONE):
        preflight.prepare(project, repo, PHASE)
    assert tip(repo, "phase/ph") is None
    assert not (repo / ".worktrees" / PHASE).exists()
    assert tip(repo, MILESTONE) == before


def test_a_failed_update_after_the_merge_keeps_the_phase_closed_and_resumes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, pull = milestone_repository(tmp_path)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    monkeypatch.setattr(
        "orchestra.stage.deliver.merge_loop.ingest_results", lambda *args: Ingested([], [])
    )
    squash = pull.squash_merge

    def merge_while_local_work_exists(number: int, expected_head: str) -> None:
        squash(number, expected_head)
        advance(repo, MILESTONE, "local work")

    monkeypatch.setattr(pull, "squash_merge", merge_while_local_work_exists)
    delivered = drive(repo, pull, FakeRunner(behave))
    merged = pull.base_tip()
    assert MILESTONE in delivered.blocker
    assert "rejected" in delivered.blocker
    assert delivered.blocked
    assert delivered.merge_commit == merged
    assert project.resolve("score:phase", PHASE)["lifecycle_state"] == "done"
    assert not pending_close(project, repo, PHASE)
    assert tip(repo, MILESTONE) != merged

    git(repo, "branch", "-f", MILESTONE, "main")
    resumed = drive(repo, pull, FakeRunner(behave))
    assert not resumed.blocked
    assert resumed.blocker == ""
    assert len(pull.squashes) == 1
    assert tip(repo, MILESTONE) == merged
