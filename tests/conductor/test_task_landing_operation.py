from __future__ import annotations

from pathlib import Path

import pytest
from test_task_land import _evidence_file, _git
from test_task_land_close import _state, _world

from orchestra.canon.project import Project
from orchestra.conductor.tasks import land_task, verification_run, wave
from orchestra.conductor.tasks.close.task_close import CODE_DONE, CODE_FAILED
from orchestra.conductor.tasks.task_landing import TaskLanding, land_and_close


def _land(project: Project, repo: Path, tmp_path: Path, **evidence: object) -> TaskLanding:
    return land_and_close(project, repo, "a", _evidence_file(tmp_path, **evidence))


def _tree(project: Project) -> Path:
    return Path(str(project.resolve("score:work-item", "a")["payload"]["write_root"]))


def _make_closing_task(project: Project) -> None:
    from canon_support import create

    create(
        project,
        "score:work-item",
        "impl",
        {
            "title": "impl",
            "phase": "ph",
            "kind": "deliver",
            "assignee": "",
            "effort": "ef",
            "executor": "inline",
            "requirements": [],
        },
    )
    impl = project.resolve("score:work-item", "impl")
    project.update(impl["id"], record_type="score:work-item", transition="in_progress")
    project.update(impl["id"], record_type="score:work-item", transition="done")
    item = project.resolve("score:work-item", "a")
    project.update(item["id"], record_type="score:work-item", payload={"depends_on": ["impl"]})


def test_r1_closes_the_task_when_evidence_and_checks_pass(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    landing = _land(project, repo, tmp_path)
    assert landing.closure.state == "done"
    assert landing.closure.code == CODE_DONE
    assert landing.closure.reasons == ()
    assert landing.landed.checks == ()
    assert _state(project) == "done"


def test_r1_returns_the_landed_task_alongside_the_closure(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    landing = _land(project, repo, tmp_path)
    assert landing.landed.task == "a"
    assert landing.landed.report_id
    assert landing.landed.revision == _git(_tree(project), "rev-parse", "HEAD")


def test_r1_refuses_a_task_that_is_not_in_progress(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    _land(project, repo, tmp_path)
    with pytest.raises(land_task.LandError, match="no in_progress work-item 'a'"):
        _land(project, repo, tmp_path)


def test_landing_cannot_open_a_continuity_question_and_still_records_evidence(
    tmp_path: Path,
) -> None:
    project, repo = _world(tmp_path)
    tree = _tree(project)
    (tree / "held.txt").write_text("pending\n")

    with pytest.raises(wave.WaveError, match="retired"):
        wave.block(project, "ph", "task:a")

    landing = _land(project, repo, tmp_path)
    assert landing.landed.report_id
    assert project.list("score:continuity-question") == []
    assert "held.txt" in _git(tree, "show", "--name-only", "--format=", "HEAD")


def test_r2_keeps_the_task_in_progress_when_evidence_fails(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    landing = _land(project, repo, tmp_path, result="fail", verdict="fail")
    assert landing.closure.state == "in_progress"
    assert landing.closure.code == CODE_FAILED
    assert "evidence result is fail" in landing.closure.reasons
    assert _state(project) == "in_progress"


def test_r2_keeps_the_task_in_progress_when_a_requirement_is_unverified(
    tmp_path: Path,
) -> None:
    project, repo = _world(tmp_path, verified=False)
    landing = _land(project, repo, tmp_path)
    assert landing.closure.state == "in_progress"
    assert landing.closure.code == CODE_FAILED
    assert landing.landed.checks == ()
    assert landing.closure.reasons == ("requirements not verified: R1",)
    assert _state(project) == "in_progress"


def test_r3_a_verified_requirement_closes_without_a_manual_acceptance(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    landing = _land(project, repo, tmp_path)
    assert landing.closure.state == "done"
    assert landing.closure.code == CODE_DONE
    assert landing.closure.question_id == ""
    assert _state(project) == "done"


def test_r3_needs_human_raises_and_writes_no_question(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    with pytest.raises(wave.WaveError, match="retired"):
        _land(project, repo, tmp_path, verdict="inconclusive", needs_human=True)
    assert project.list("score:continuity-question") == []
    assert _state(project) == "in_progress"


def test_r4_needs_human_does_not_open_a_blocking_question(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    with pytest.raises(wave.WaveError, match="retired"):
        _land(project, repo, tmp_path, verdict="inconclusive", needs_human=True)
    assert project.list("score:continuity-question") == []


def test_r4_opens_no_question_when_nothing_needs_a_human(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    landing = _land(project, repo, tmp_path)
    assert landing.closure.question_id == ""
    assert project.list("score:continuity-question") == []


def test_r15_a_closing_task_makes_no_task_commit(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    _make_closing_task(project)
    tree = _tree(project)
    head = _git(tree, "rev-parse", "HEAD")
    (tree / "work.txt").write_text("work\n")
    landing = _land(project, repo, tmp_path)
    assert landing.landed.commit == ""
    assert landing.landed.revision == head
    assert _git(tree, "rev-parse", "HEAD") == head
    assert landing.closure.state == "in_progress"


def test_r15_a_closing_task_runs_phase_closing_checks_before_closure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo = _world(tmp_path)
    _make_closing_task(project)
    states: list[str] = []
    real = verification_run.run_closing_checks

    def spy(asked: Project, landed: land_task.LandedTask) -> verification_run.VerificationRun:
        states.append(_state(asked))
        return real(asked, landed)

    monkeypatch.setattr(verification_run, "run_closing_checks", spy)
    landing = _land(project, repo, tmp_path)
    assert states == ["in_progress"]
    assert landing.closure.state == "in_progress"
    assert landing.closure.reasons == ("no active acceptance checks",)
    assert _state(project) == "in_progress"
