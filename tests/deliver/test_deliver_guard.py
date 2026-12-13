from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from canon_support import create
from deliver_run_support import (
    PHASE_CHECKS,
    REVIEW_PASS,
    Call,
    FakeRunner,
    start_run,
    write_tasks,
)
from deliver_support import PHASE, add_blueprint, add_item, git, make_world

from orchestra import cli
from orchestra.canon.job import JOB_ENV
from orchestra.canon.project import Project
from orchestra.stage import deliver
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.context import Run
from orchestra.stage.deliver.guard import UnsafeJob, change_since, outside, snapshot
from orchestra.stage.deliver.verify_loop import verify

_SANDBOX_OFF = '[deliver]\nsandbox = "off"\n'


def _world(tmp_path: Path, config: str = "") -> tuple[Project, Path]:
    project, repo = make_world(tmp_path, items={}, blueprint=False, config=config)
    add_item(project, "a", executor="subagent")
    add_blueprint(project)
    return project, repo


def _stopped_build(run: Run) -> str:
    head = git(run.ready.place.worktree, "rev-parse", "HEAD")
    with pytest.raises(UnsafeJob) as stopped:
        build(run)
    assert git(run.ready.place.worktree, "rev-parse", "HEAD") == head
    assert run.project.list("conductor:execution-report") == []
    assert [item.lifecycle_state for item in run.items()] == ["in_progress"]
    return str(stopped.value)


def test_a_clean_run_passes_beside_an_uncommitted_file_of_the_primary_checkout(
    tmp_path: Path,
) -> None:
    project, repo = _world(tmp_path)
    (repo / "mine.txt").write_text("an uncommitted file of the human\n")
    run = start_run(project, repo, FakeRunner())

    assert build(run) is None


@pytest.mark.parametrize(
    ("allowed", "rejected"),
    [(("**",), ()), ((), ("a.py", "src/b.py")), (("src/**",), ("a.py",))],
)
def test_a_path_outside_the_allowed_globs_is_rejected(
    allowed: tuple[str, ...], rejected: tuple[str, ...]
) -> None:
    assert outside(("a.py", "src/b.py"), allowed) == rejected


def test_the_changed_files_hold_only_what_the_job_changed(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)

    def behave(call: Call) -> None:
        (call.cwd / "new.txt").write_text("new\n")
        (call.cwd / "base.txt").unlink()

    run = start_run(project, repo, FakeRunner(behave))
    tree = run.ready.place.worktree
    (tree / "earlier.txt").write_text("left by an earlier step\n")

    result = run.job("build", "a", "prompt", tree, route=run.role_route("repair"))

    assert result.files_changed == ["base.txt", "new.txt"]


def test_a_job_that_commits_stops_the_run(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)

    def behave(call: Call) -> None:
        write_tasks(call)
        git(call.cwd, "add", "-A")
        git(call.cwd, "commit", "-qm", "mine")

    message = _stopped_build(start_run(project, repo, FakeRunner(behave)))

    tree = repo / ".worktrees" / "ph--a"
    assert "build a:" in message
    assert str(tree) in message
    assert "HEAD moved" in message
    assert "changed a.txt" in message
    assert git(tree, "log", "-1", "--format=%s") == "mine"


def test_a_job_that_switches_the_branch_stops_the_run(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)

    def behave(call: Call) -> None:
        git(call.cwd, "switch", "-qc", "elsewhere")

    message = _stopped_build(start_run(project, repo, FakeRunner(behave)))

    assert "branch changed from task/ph/a to elsewhere" in message


def test_primary_checkout_edits_and_branch_switches_do_not_stop_a_sandboxed_run(
    tmp_path: Path,
) -> None:
    project, repo = _world(tmp_path)

    def behave(call: Call) -> None:
        assert call.sandbox is True
        write_tasks(call)
        (repo / "human.txt").write_text("edited by human during deliver\n")
        git(repo, "switch", "-qc", "human-branch")

    assert build(start_run(project, repo, FakeRunner(behave))) is None


@pytest.mark.parametrize("unowned", [".", ".worktrees/phase-ph", ".worktrees/ph--other"])
def test_a_write_into_an_unowned_worktree_stops_the_run(tmp_path: Path, unowned: str) -> None:
    project, repo = _world(tmp_path, _SANDBOX_OFF)
    written: list[Path] = []

    def behave(call: Call) -> None:
        assert call.sandbox is False
        write_tasks(call)
        (written[0] / "stray.txt").write_text("stray\n")

    run = start_run(project, repo, FakeRunner(behave))
    root = run.ready.place.worktree if unowned == ".worktrees/phase-ph" else repo / unowned
    if not root.exists():
        git(repo, "worktree", "add", "-q", "--detach", str(root), "main")
    written.append(root)

    message = _stopped_build(run)

    assert (
        f"an unowned worktree changed while build a jobs ran in {root}: changed stray.txt"
        in message
    )
    assert (root / "stray.txt").exists()


def test_a_further_edit_of_an_already_dirty_primary_file_stops_the_run(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, _SANDBOX_OFF)
    (repo / "base.txt").write_text("edited before the run\n")

    def behave(call: Call) -> None:
        (repo / "base.txt").write_text("edited by the job\n")

    message = _stopped_build(start_run(project, repo, FakeRunner(behave)))

    assert "changed base.txt" in message


def _commit(repo: Path, name: str) -> str:
    (repo / name).write_text(f"{name}\n")
    git(repo, "add", name)
    git(repo, "commit", "-qm", name)
    return git(repo, "rev-parse", "HEAD")


def _publish(repo: Path, branch: str, commit: str) -> None:
    git(repo, "update-ref", f"refs/remotes/origin/{branch}", commit)


def _set_default(repo: Path, branch: str) -> None:
    git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", f"refs/remotes/origin/{branch}")


@pytest.mark.parametrize("default", ["main", "trunk"])
def test_a_pull_of_the_default_branch_in_the_primary_checkout_does_not_stop_the_run(
    tmp_path: Path, default: str
) -> None:
    project, repo = _world(tmp_path, _SANDBOX_OFF)
    (repo / "mine.txt").write_text("an uncommitted file of the human\n")
    git(repo, "switch", "-qC", default)
    _set_default(repo, default)

    def behave(call: Call) -> None:
        write_tasks(call)
        _publish(repo, default, _commit(repo, "upstream.txt"))

    assert build(start_run(project, repo, FakeRunner(behave))) is None


def test_a_pull_without_origin_head_stops_the_run(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, _SANDBOX_OFF)

    def behave(call: Call) -> None:
        _publish(repo, "main", _commit(repo, "upstream.txt"))

    message = _stopped_build(start_run(project, repo, FakeRunner(behave)))

    assert "HEAD moved" in message


def test_only_a_snapshot_that_follows_pulls_accepts_one(tmp_path: Path) -> None:
    _, repo = _world(tmp_path)
    _set_default(repo, "main")
    strict, following = snapshot(repo), snapshot(repo, follows_pull=True)

    _publish(repo, "main", _commit(repo, "upstream.txt"))

    assert change_since(repo, strict).moves
    assert not change_since(repo, following).moves
    assert not change_since(repo, following).paths


def test_a_write_next_to_a_pull_still_stops_the_run(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, _SANDBOX_OFF)
    _set_default(repo, "main")

    def behave(call: Call) -> None:
        _publish(repo, "main", _commit(repo, "upstream.txt"))
        (repo / "stray.txt").write_text("stray\n")

    message = _stopped_build(start_run(project, repo, FakeRunner(behave)))

    assert f"jobs ran in {repo}: changed stray.txt" in message


def test_an_unpublished_commit_in_the_primary_checkout_stops_the_run(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, _SANDBOX_OFF)
    _publish(repo, "main", git(repo, "rev-parse", "HEAD"))
    _set_default(repo, "main")

    def behave(call: Call) -> None:
        _commit(repo, "local.txt")

    message = _stopped_build(start_run(project, repo, FakeRunner(behave)))

    assert "HEAD moved" in message
    assert "changed local.txt" in message


def test_a_move_back_to_an_older_published_commit_stops_the_run(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, _SANDBOX_OFF)
    _publish(repo, "main", _commit(repo, "newer.txt"))
    _set_default(repo, "main")

    def behave(call: Call) -> None:
        git(repo, "reset", "-q", "--hard", "HEAD~1")

    message = _stopped_build(start_run(project, repo, FakeRunner(behave)))

    assert "HEAD moved" in message


def test_a_published_commit_on_another_branch_stops_the_run(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, _SANDBOX_OFF)
    git(repo, "switch", "-qc", "feature")
    _set_default(repo, "main")

    def behave(call: Call) -> None:
        _publish(repo, "feature", _commit(repo, "upstream.txt"))

    message = _stopped_build(start_run(project, repo, FakeRunner(behave)))

    assert "HEAD moved" in message


def _write_report(project: Project) -> None:
    payload = {"work_item": "a", "result": "pass", "verdict": "pass", "revision": "abc"}
    create(project, "conductor:execution-report", "a", payload)


def _rewrite_phase(project: Project) -> None:
    (phase,) = project.list("score:phase")
    project.supersede(
        phase["id"],
        record_type="score:phase",
        body=f"{phase.get('body')}\n\nmore",
        expected_revision=phase["revision"],
    )


def _write_check_run(project: Project) -> None:
    payload = {
        "phase": PHASE,
        "criterion_id": "other",
        "method": "check",
        "effort": project.list("score:effort")[0]["subject"],
        "revision": "abc",
        "result": "pass",
        "evidence_kind": "integration",
        "runner": "orchestra",
        "signed_by": "",
    }
    create(project, "tuner:check-run", "other", payload, "log")


@pytest.mark.parametrize("write", [_write_report, _rewrite_phase, _write_check_run])
def test_a_phase_record_that_a_job_writes_stops_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, write: Callable[[Project], None]
) -> None:
    project, repo = _world(tmp_path)

    def behave(call: Call) -> None:
        write_tasks(call)
        monkeypatch.delenv(JOB_ENV, raising=False)
        write(project)

    run = start_run(project, repo, FakeRunner(behave))

    with pytest.raises(UnsafeJob, match="build a jobs ran while records of phase ph changed"):
        build(run)

    assert git(repo / ".worktrees" / "ph--a", "status", "--porcelain") == "?? a.txt"


def test_a_record_outside_the_phase_does_not_stop_the_run(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)

    def behave(call: Call) -> None:
        write_tasks(call)
        create(project, "score:effort", "unrelated", {"goal": "g", "kind": "deliver"})

    assert build(start_run(project, repo, FakeRunner(behave))) is None


def test_a_review_job_that_writes_stops_the_run_before_its_check_run(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, PHASE_CHECKS)

    def behave(call: Call) -> str | None:
        if call.role != "review":
            write_tasks(call)
            return None
        (call.cwd / "note.txt").write_text("note\n")
        return REVIEW_PASS

    run = start_run(project, repo, FakeRunner(behave))
    assert build(run) is None

    with pytest.raises(UnsafeJob, match=r"review ph: a read-only job .* changed note.txt"):
        verify(run)

    checks = [record["payload"].get("check_name") for record in project.list("tuner:check-run")]
    assert "review" not in checks


def test_an_unsafe_job_exits_two(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _, repo = _world(tmp_path)
    monkeypatch.chdir(repo)

    def stop(*args: object, **kwargs: object) -> deliver.Delivered:
        raise UnsafeJob("build a: a job broke the safety rules")

    monkeypatch.setattr(deliver, "deliver", stop)

    assert cli.main(["deliver", "run", PHASE]) == 2
    assert "build a: a job broke the safety rules" in capsys.readouterr().err
