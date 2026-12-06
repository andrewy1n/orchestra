from __future__ import annotations

from pathlib import Path

import pytest
from test_task_land import PHASE, _evidence_file, _git, _world

from orchestra.canon.project import Project
from orchestra.conductor.tasks.close import task_close
from orchestra.conductor.tasks.task_landing import TaskLanding, land_and_close


class _CloseFailed(RuntimeError):
    pass


def _fail_next_close(monkeypatch: pytest.MonkeyPatch) -> None:
    real = task_close.close
    calls: list[int] = []

    def close(*args: object, **kwargs: object) -> task_close.Closure:
        calls.append(1)
        if len(calls) == 1:
            raise _CloseFailed("closure failed after landing")
        return real(*args, **kwargs)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(task_close, "close", close)


def _land(project: Project, repo: Path, tmp_path: Path) -> TaskLanding:
    return land_and_close(project, repo, "a", _evidence_file(tmp_path))


def _land_then_retry_after_failed_close(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> tuple[Project, Path, TaskLanding, str]:
    project, repo, tree = _world(tmp_path)
    (tree / "work.txt").write_text("work\n")
    _fail_next_close(monkeypatch)
    with pytest.raises(_CloseFailed):
        _land(project, repo, tmp_path)
    first_head = _git(tree, "rev-parse", "HEAD")
    return project, tree, _land(project, repo, tmp_path), first_head


def _task_commits(tree: Path) -> list[str]:
    return _git(tree, "rev-list", f"phase/{PHASE}..HEAD").split()


def test_r9_a_retry_after_a_failed_close_creates_no_new_task_commit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _, tree, retry, first_head = _land_then_retry_after_failed_close(monkeypatch, tmp_path)
    assert retry.landed.commit == ""
    assert _git(tree, "rev-parse", "HEAD") == first_head
    assert _task_commits(tree) == [first_head]


def test_r9_a_retry_after_an_unverified_requirement_creates_no_new_task_commit(
    tmp_path: Path,
) -> None:
    project, repo, tree = _world(tmp_path)
    (tree / "work.txt").write_text("work\n")
    first = _land(project, repo, tmp_path)
    assert first.closure.state == "in_progress"
    assert first.closure.reasons == ("requirements not verified: R1",)
    retry = _land(project, repo, tmp_path)
    assert retry.landed.commit == ""
    assert retry.landed.revision == first.landed.revision
    assert _task_commits(tree) == [first.landed.commit]


def test_r10_a_retry_after_a_failed_close_reuses_the_first_execution_report(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    project, _, retry, _ = _land_then_retry_after_failed_close(monkeypatch, tmp_path)
    reports = project.list("conductor:execution-report")
    assert [r["id"] for r in reports] == [retry.landed.report_id]


def test_r10_a_retry_after_an_unverified_requirement_reuses_the_first_execution_report(
    tmp_path: Path,
) -> None:
    project, repo, tree = _world(tmp_path)
    (tree / "work.txt").write_text("work\n")
    first = _land(project, repo, tmp_path)
    retry = _land(project, repo, tmp_path)
    assert retry.landed.report_id == first.landed.report_id
    assert len(project.list("conductor:execution-report")) == 1


def test_r11_a_retry_after_a_failed_close_does_not_run_acceptance_checks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    project, repo, tree = _world(tmp_path)
    (tree / "work.txt").write_text("work\n")
    before = {run["id"] for run in project.list("tuner:check-run")}
    _fail_next_close(monkeypatch)
    with pytest.raises(_CloseFailed):
        _land(project, repo, tmp_path)
    first_head = _git(tree, "rev-parse", "HEAD")
    retry = _land(project, repo, tmp_path)
    assert retry.landed.revision == first_head
    assert retry.landed.checks == ()
    assert {run["id"] for run in project.list("tuner:check-run")} == before


def test_r11_a_retry_records_no_acceptance_check_run(tmp_path: Path) -> None:
    project, repo, tree = _world(tmp_path, verified=False)
    (tree / "work.txt").write_text("work\n")
    first = _land(project, repo, tmp_path)
    retry = _land(project, repo, tmp_path)
    assert first.landed.checks == ()
    assert retry.landed.checks == ()
    assert project.list("score:acceptance") == []
    assert project.list("tuner:check-run") == []


def test_r12_a_closure_after_a_new_commit_ignores_check_runs_of_the_earlier_revision(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    project, repo, tree = _world(tmp_path)
    (tree / "work.txt").write_text("work\n")
    _fail_next_close(monkeypatch)
    with pytest.raises(_CloseFailed):
        _land(project, repo, tmp_path)
    (tree / "more.txt").write_text("more\n")
    second = _land(project, repo, tmp_path)
    assert second.closure.state == "in_progress"
    assert second.closure.reasons == ("requirements not verified: R1",)
    assert project.resolve("score:work-item", "a")["lifecycle_state"] == "in_progress"


def test_r12_close_does_not_consult_decide_close_without_acceptance_checks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    project, repo, tree = _world(tmp_path)
    (tree / "work.txt").write_text("work\n")
    _fail_next_close(monkeypatch)
    with pytest.raises(_CloseFailed):
        _land(project, repo, tmp_path)
    (tree / "more.txt").write_text("more\n")
    calls: list[str] = []

    def spy(*_args: object, **_kwargs: object) -> task_close.CloseDecision:
        calls.append("decide")
        return task_close.CloseApproval()

    monkeypatch.setattr(task_close, "decide_close", spy)
    second = _land(project, repo, tmp_path)
    assert calls == []
    assert second.landed.checks == ()
    assert second.closure.state == "in_progress"
    report = project.get(second.landed.report_id, "conductor:execution-report")
    assert report["payload"]["revision"] == second.landed.revision
    assert len(project.list("conductor:execution-report")) == 2
