"""Workflow start raises, and light phase progress uses current records."""

from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import create, make_project
from conductor_support import write_policy
from conftest import git

from orchestra.canon.errors import StaleWriteError
from orchestra.canon.project import Project
from orchestra.canon.validation import ValidationError
from orchestra.conductor.phases.progress import phase_progress
from orchestra.conductor.phases.workflow.workflow import (
    WorkflowRunError,
    next_actions,
    preview_run,
    start_previewed_run,
    start_run,
)
from orchestra.conductor.tasks import wave
from orchestra.conductor.tasks.plan_review import gated_task_plan_review
from orchestra.score.planning.phase import current_phase_model
from orchestra.score.workflow.workflow_blockers import open_plan_reviews

EFFORT = "run-effort"
PHASE_BODY = (
    "## Problem\nMeet the contract.\n"
    "## Requirements\nR1: Preserve workflow behavior.\n"
    "## Approach\nUse the reviewed design.\n"
    "## Exit criteria\nVerify the result.\n"
)


def _project(tmp_path: Path) -> Project:
    project = make_project(tmp_path)
    create(
        project,
        "score:effort",
        EFFORT,
        {"goal": "Workflow", "kind": "deliver", "autonomy": "gated"},
    )
    return project


def _phase(project: Project, slug: str, ordinal: int, body: str = PHASE_BODY) -> None:
    create(
        project,
        "score:phase",
        slug,
        {"title": slug, "ordinal": ordinal, "effort": EFFORT, "weight": "light"},
        body,
    )


def _work(project: Project, phase: str, subject: str, *, needs: list[str] | None = None) -> None:
    payload: dict[str, object] = {
        "title": subject,
        "phase": phase,
        "kind": "deliver",
        "assignee": "",
        "effort": EFFORT,
        "requirements": ["R1"],
    }
    if needs is not None:
        payload["depends_on"] = needs
    create(project, "score:work-item", subject, payload, "## Description\nImplement R1.")


def _done(project: Project, subject: str, result: str = "pass") -> None:
    task = project.resolve("score:work-item", subject)
    project.update(task["id"], record_type="score:work-item", transition="in_progress")
    project.update(task["id"], record_type="score:work-item", transition="done")
    create(
        project,
        "conductor:execution-report",
        subject,
        {
            "work_item": subject,
            "result": result,
            "verdict": result,
            "revision": "deadbeef",
            "effort": EFFORT,
        },
    )


def _assess(project: Project, phase: str = "p1") -> phase_progress.PhaseProgress:
    records = project.records()
    model = current_phase_model(phase, records)
    assert model is not None
    return phase_progress.assess(phase_progress.phase_facts(project, records, model))


def test_unknown_custom_playbook_is_rejected_before_writes(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    before = project.records()

    with pytest.raises(WorkflowRunError, match="unsupported"):
        preview_run(project, EFFORT, "p1", "custom-playbook")

    assert project.records() == before


def test_start_run_is_retired_and_previewed_start_still_rejects_a_stale_snapshot(
    tmp_path: Path,
) -> None:
    project = _project(tmp_path)
    created = create(
        project,
        "score:phase",
        "p1",
        {"title": "p1", "ordinal": 1, "effort": EFFORT, "weight": "light"},
        PHASE_BODY,
    )
    preview = preview_run(project, EFFORT, "p1", "phase")
    project.update(created["id"], record_type="score:phase", body=PHASE_BODY + "\nChanged.")

    with pytest.raises(WorkflowRunError, match="score:run is retired"):
        start_run(project, preview)
    with pytest.raises(StaleWriteError, match="snapshot changed"):
        start_previewed_run(project, preview, project.change_token())
    with pytest.raises(ValidationError, match="score:run"):
        create(
            project,
            "score:run",
            "retired-run",
            {
                "effort": EFFORT,
                "operation": "phase",
                "phases": ["p1"],
                "requested_steps": ["spec"],
                "definition_version": "1",
            },
        )
    assert project.get(created["id"])["lifecycle_state"] == "planned"


def test_missing_run_still_fails_to_read(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    with pytest.raises(WorkflowRunError, match="missing"):
        next_actions(project, "missing-run")


def test_open_work_stays_on_execute(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    _work(project, "p1", "task-p1")
    progress = _assess(project)
    assert progress.current == "execute"
    assert progress.reason == "task 'task-p1' is not done"


def test_failed_report_stays_on_execute(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    _work(project, "p1", "task-p1")
    _done(project, "task-p1", "fail")
    progress = _assess(project)
    assert progress.current == "execute"
    assert "result='fail'" in progress.reason
    assert "verdict='fail'" in progress.reason


def test_light_parallel_work_does_not_require_an_integration_report(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    _work(project, "p1", "task-a")
    _work(project, "p1", "task-b")
    records = project.records()
    phase = current_phase_model("p1", records)
    assert phase is not None
    assert phase_progress.integration_state(records, phase) == "not-required"
    with pytest.raises(ValidationError, match="conductor:integration-report"):
        create(
            project,
            "conductor:integration-report",
            "p1-integration",
            {"phase": "p1", "effort": EFFORT, "result": "pass", "revision": "deadbeef"},
        )


def test_continuity_questions_and_plan_reviews_are_not_written(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    with pytest.raises(ValidationError, match="score:continuity-question"):
        create(
            project,
            "score:continuity-question",
            EFFORT,
            {"owner": "user", "blocking": True, "phase": "p1", "scope": "task:task-p1"},
        )
    with pytest.raises(wave.WaveError, match="retired"):
        wave.block(project, "p1", "task:task-p1")
    records = project.records()
    phase = current_phase_model("p1", records)
    assert phase is not None
    assert open_plan_reviews(records, ("p1",)) == []
    assert gated_task_plan_review(project, records, phase, project.change_token()) == ()


def test_verify_without_a_passing_requirement_stays_on_analyze(tmp_path: Path) -> None:
    project = _project(tmp_path)
    write_policy(project.project_root)
    _phase(project, "p1", 1, PHASE_BODY + "## Landing\nBranch phase/p1.\n")
    _work(project, "p1", "task-p1")
    _done(project, "task-p1")
    progress = _assess(project)
    assert progress.current == "verify"
    assert progress.reason == "analyze"


def test_review_check_run_moves_verify_past_analyze(tmp_path: Path) -> None:
    project = _project(tmp_path)
    write_policy(project.project_root)
    root = project.project_root
    git(root, "branch", "-M", "main")
    worktree = root / ".worktrees" / "p1"
    added = git(root, "worktree", "add", "-q", str(worktree), "HEAD")
    assert added.returncode == 0, added.stderr
    head = git(worktree, "rev-parse", "HEAD")
    assert head.returncode == 0, head.stderr
    revision = head.stdout.strip()
    _phase(project, "p1", 1, PHASE_BODY + "## Landing\nBranch phase/p1.\n")
    _work(project, "p1", "task-p1")
    _done(project, "task-p1")
    create(
        project,
        "tuner:check-run",
        "r1",
        {
            "criterion_id": "R1",
            "result": "pass",
            "revision": revision,
            "method": "check",
            "signed_by": "",
            "effort": EFFORT,
        },
    )
    create(
        project,
        "tuner:check-run",
        "p1-review",
        {
            "criterion_id": "p1-review",
            "result": "pass",
            "revision": revision,
            "method": "review",
            "evidence_kind": "review",
            "signed_by": "",
            "effort": EFFORT,
        },
    )
    create(
        project,
        "conductor:proof-packet",
        "p1",
        {
            "phase": "p1",
            "effort": EFFORT,
            "revision": revision,
            "base": "abc",
            "kind": "claims",
        },
    )
    progress = _assess(project)
    assert progress.current in {"verify", "land"}
    assert progress.reason in {"reviewer", "gate", "proof", "no-landing", "stale-proof"}
