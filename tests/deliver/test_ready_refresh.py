from __future__ import annotations

import io
from pathlib import Path

import pytest
from deliver_run_support import Call, FakeClock, FakeRunner, needs_work
from deliver_support import PHASE, git

from orchestra.canon.project import Project
from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents.telemetry import read_events
from orchestra.conductor.landing.merge_evidence import EvidenceSnapshot
from orchestra.config.project_config import ProjectConfig
from orchestra.stage.deliver import Delivered, deliver
from orchestra.views.cli import architecture_context, render_brief
from tests.deliver.test_merge_loop_base import decisions, reasons
from tests.deliver.test_merge_loop_ci import CONFIG, Pull, behave, repository


def drive(
    repo: Path,
    pull: Pull,
    runner: FakeRunner,
    clock: FakeClock | None = None,
    *,
    update_ready: bool = False,
) -> Delivered:
    clock = clock or FakeClock()
    return deliver(
        Workspace.resolve(repo),
        repo,
        PHASE,
        stream=io.StringIO(),
        render_brief=render_brief,
        architecture_context=architecture_context,
        adapter_for=lambda spec: runner,
        client_for=lambda root: pull,
        clock=clock.time,
        sleep=clock.sleep,
        cwd=repo,
        auto_merge=False,
        update_ready=update_ready,
    )


def ready(tmp_path: Path) -> tuple[Project, Path, Pull, str]:
    project, repo, pull = repository(tmp_path, CONFIG)
    delivered = drive(repo, pull, FakeRunner(behave))
    assert not delivered.blocked
    assert pull.opened and not pull.draft
    return project, repo, pull, pull.head


def change_base(repo: Path, path: str, text: str) -> None:
    (repo / path).write_text(text)
    git(repo, "add", path)
    git(repo, "commit", "-qm", "base change")


def outcome_body(project: Project) -> str:
    return project.resolve("score:phase", PHASE).get("body") or ""


def refuse_ci(monkeypatch: pytest.MonkeyPatch) -> None:
    def collect(root: Path, url: str, config: ProjectConfig) -> EvidenceSnapshot:
        raise AssertionError("refresh must not wait for CI")

    monkeypatch.setattr("orchestra.stage.deliver.merge_loop.collect_evidence", collect)


def test_a_shared_base_change_updates_verifies_and_rewrites_the_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, pull, old_head = ready(tmp_path)
    refuse_ci(monkeypatch)
    change_base(repo, "a.txt", "a\n")
    clock = FakeClock()
    runner = FakeRunner(behave)
    delivered = drive(repo, pull, runner, clock, update_ready=True)
    tree = repo / ".worktrees" / "ph"
    new_head = git(tree, "rev-parse", "HEAD")
    assert not delivered.blocked
    assert delivered.result == "ready"
    assert new_head != old_head
    assert git(tree, "rev-parse", "HEAD^2") == git(repo, "rev-parse", "main")
    assert pull.head == new_head
    assert "review" in runner.roles()
    assert "outcome" in runner.roles()
    assert f"head={new_head}" in outcome_body(project)
    assert clock.sleeps == []
    assert pull.squashes == []
    assert not pull.draft


def test_an_unrelated_base_change_leaves_the_ready_head(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, pull, old_head = ready(tmp_path)
    refuse_ci(monkeypatch)
    change_base(repo, "other.txt", "from main\n")
    runner = FakeRunner(behave)
    delivered = drive(repo, pull, runner, update_ready=True)
    tree = repo / ".worktrees" / "ph"
    assert not delivered.blocked
    assert git(tree, "rev-parse", "HEAD") == pull.head == old_head
    assert runner.roles() == []
    assert f"head={old_head}" in outcome_body(project)
    assert pull.squashes == []


def test_an_unresolved_conflict_writes_a_merge_decision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, pull, old_head = ready(tmp_path)
    refuse_ci(monkeypatch)
    change_base(repo, "a.txt", "from main\n")
    pull.conflicting = True

    def refuse(call: Call) -> str | None:
        if call.role != "resolve":
            return behave(call)
        return "BLOCKED main: contract-repo: cannot reconcile the changes"

    delivered = drive(repo, pull, FakeRunner(refuse), update_ready=True)
    tree = repo / ".worktrees" / "ph"
    assert delivered.blocked
    assert not delivered.draft
    assert "cannot reconcile the changes" in delivered.blocker
    assert git(tree, "rev-parse", "HEAD") == pull.head == old_head
    assert not pull.draft
    assert decisions(project) == ["blocked"]
    assert reasons(project) == ["conflicts"]


def test_a_failed_verification_returns_the_draft_blocker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, pull, old_head = ready(tmp_path)
    refuse_ci(monkeypatch)
    change_base(repo, "a.txt", "a\n")

    def fail_review(call: Call) -> str | None:
        if call.role == "review":
            return needs_work("judgment").replace("a.py:1", "a.txt:1")
        return behave(call)

    delivered = drive(repo, pull, FakeRunner(fail_review), update_ready=True)
    tree = repo / ".worktrees" / "ph"
    new_head = git(tree, "rev-parse", "HEAD")
    assert delivered.draft
    assert delivered.blocked
    assert delivered.blocker == "the review needs a human decision: R1: a is silent"
    assert new_head != old_head
    assert pull.draft
    assert pull.head == new_head
    assert project.list("conductor:merge-decision") == []
    blocked = [event for event in read_events(repo, PHASE) if event.kind == "BLOCKED"]
    assert blocked
    assert blocked[-1].fields["reason"] == "review-blocking"


def test_a_base_that_stays_stale_stops_after_three_rounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, pull, old_head = ready(tmp_path)
    refuse_ci(monkeypatch)
    change_base(repo, "a.txt", "from main 0\n")
    pull.conflicting = True
    published = pull.push_branch
    moves = 0

    def push_and_move(remote: str, branch: str) -> None:
        nonlocal moves
        published(remote, branch)
        moves += 1
        change_base(repo, "a.txt", f"from main {moves}\n")

    pull.push_branch = push_and_move

    def resolve(call: Call) -> str | None:
        if call.role != "resolve":
            return behave(call)
        (call.cwd / "a.txt").write_text(f"a\nfrom main {moves}\n")
        return None

    runner = FakeRunner(resolve)
    delivered = drive(repo, pull, runner, update_ready=True)
    tree = repo / ".worktrees" / "ph"
    assert delivered.blocked
    assert not delivered.draft
    assert "after three updates" in delivered.blocker
    assert git(tree, "rev-parse", "HEAD") != old_head
    assert runner.roles().count("resolve") == 3
    assert moves == 3
    assert decisions(project) == ["blocked"]
    assert reasons(project) == ["conflicts"]
    assert not pull.draft
