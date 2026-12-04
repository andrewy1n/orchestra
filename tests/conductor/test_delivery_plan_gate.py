from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from test_workflow_progress import _phase, _plan, _project, _review, _start

from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.tasks import wave
from orchestra.conductor.tasks.redispatch.task_redispatch import RedispatchError, redispatch
from orchestra.tools import Git

PHASE = "p1"
TASK = "task-p1"
CONFIG = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{{tests}}", "--junitxml={{report}}"]

[checks.sign]
kind = "static"
gate = "{gate}"
command = "echo ran >> ran.log; test ! -e refuse.flag"

[levels.plan]
trigger = "plan-approve"
budget = 60
checks = ["sign"]
"""
LANDING = "## Landing\n\n- Branch: `phase/p1`\n- Worktree: `{root}`\n- Base: `main`\n"


def _delivery(root: Path, *, gate: str = "block", autonomy: str = "gated") -> Project:
    project = _project(root, autonomy=autonomy)
    _phase(project, PHASE, 1)
    _plan(project, PHASE)
    _review(project, PHASE, "spec")
    _review(project, PHASE, "design")
    _start(project, PHASE, "deliver")
    (root / "orchestra.toml").write_text(CONFIG.format(gate=gate), encoding="utf-8")
    git = Git(root)
    git.text("config", "user.email", "t@example.com")
    git.text("config", "user.name", "t")
    git.text("add", "orchestra.toml")
    git.text("commit", "-q", "--allow-empty", "-m", "seed")
    (root / "refuse.flag").write_text("x", encoding="utf-8")
    return project


def _of_type(project: Project, record_type: str) -> list[Record]:
    return [r for r in project.records() if r["record_type"] == record_type]


def _results(project: Project) -> list[str]:
    return [str(r["payload"]["result"]) for r in _of_type(project, "tuner:check-run")]


def _task_reviews(project: Project) -> list[Record]:
    return [r for r in _of_type(project, "score:step-review") if r["payload"]["step"] == "tasks"]


def _wave(project: Project, root: Path) -> Callable[[], object]:
    return lambda: wave.start(project, root, PHASE)


def _again(project: Project, root: Path) -> Callable[[], object]:
    task = project.resolve("score:work-item", TASK)
    return lambda: redispatch(project, TASK, expected_revision=task["revision"])


def _dispatch(project: Project, root: Path, path: str) -> tuple[Callable[[], object], type]:
    if path == "redispatch":
        task = project.resolve("score:work-item", TASK)
        project.update(task["id"], transition="in_progress")
        return _again(project, root), RedispatchError
    return _wave(project, root), wave.WaveError


paths = pytest.mark.parametrize("path", ["wave", "redispatch"])


@paths
def test_blocking_plan_check_refuses_the_delivery_review(tmp_path: Path, path: str) -> None:
    project = _delivery(tmp_path)
    dispatch, error = _dispatch(project, tmp_path, path)
    task = project.resolve("score:work-item", TASK)
    questions = _of_type(project, "score:continuity-question")

    with pytest.raises(error, match="sign"):
        dispatch()

    assert not _task_reviews(project)
    assert _results(project) == ["fail"]
    assert project.resolve("score:work-item", TASK) == task
    assert _of_type(project, "score:continuity-question") == questions

    (tmp_path / "refuse.flag").unlink()
    dispatch()

    assert len(_task_reviews(project)) == 1
    assert sorted(_results(project)) == ["fail", "pass"]


@paths
def test_advisory_plan_check_dispatches_and_warns(
    tmp_path: Path, path: str, capsys: pytest.CaptureFixture[str]
) -> None:
    project = _delivery(tmp_path, gate="advise")
    dispatch, _ = _dispatch(project, tmp_path, path)

    dispatch()

    assert len(_task_reviews(project)) == 1
    assert _results(project) == ["fail"]
    assert "sign" in capsys.readouterr().err


@paths
def test_unreadable_config_refuses_the_delivery_review(tmp_path: Path, path: str) -> None:
    project = _delivery(tmp_path)
    dispatch, error = _dispatch(project, tmp_path, path)
    (tmp_path / "orchestra.toml").write_text("not = [toml", encoding="utf-8")

    with pytest.raises(error, match="plan-approve"):
        dispatch()

    assert not _task_reviews(project)


def test_blocking_plan_check_refuses_before_the_runner_path(tmp_path: Path) -> None:
    project = _delivery(tmp_path)
    phase = project.resolve("score:phase", PHASE)
    project.update(phase["id"], body=phase.get("body", "") + "\n" + LANDING.format(root=tmp_path))
    _review(project, PHASE, "spec")
    _review(project, PHASE, "design")

    with pytest.raises(wave.WaveError, match="sign"):
        wave.start(project, tmp_path, PHASE)

    assert project.resolve("score:work-item", TASK)["lifecycle_state"] == "planned"
    assert not _task_reviews(project)


def test_autonomous_effort_writes_no_review_and_runs_no_plan_checks(tmp_path: Path) -> None:
    project = _delivery(tmp_path, autonomy="auto-phases")

    wave.start(project, tmp_path, PHASE)

    assert not _task_reviews(project)
    assert not _results(project)
    assert not (tmp_path / "ran.log").exists()
