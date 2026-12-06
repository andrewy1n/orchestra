"""Light phase progress no longer starts a score:run or writes a step review."""

from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import create, make_project

from orchestra.canon.project import Project
from orchestra.canon.validation import ValidationError
from orchestra.conductor.phases.progress import phase_progress
from orchestra.conductor.phases.workflow.workflow import WorkflowRunError, preview_run, start_run
from orchestra.conductor.phases.workflow.workflow_review import record_step_review
from orchestra.score.planning.phase import current_phase_model
from orchestra.score.workflow.workflow_reviews import WorkflowReviewError

EFFORT = "run-effort"
BODY = (
    "## Problem\nMeet the contract.\n"
    "## Requirements\nR1: Preserve workflow behavior.\n"
    "## Approach\nUse the reviewed design.\n"
    "## Exit criteria\nVerify the result.\n"
)


def _project(tmp_path: Path) -> Project:
    project = make_project(tmp_path)
    create(project, "score:effort", EFFORT, {"goal": "Workflow", "kind": "deliver"})
    return project


def _phase(project: Project, slug: str, ordinal: int, body: str = BODY) -> None:
    create(
        project,
        "score:phase",
        slug,
        {"title": slug, "ordinal": ordinal, "effort": EFFORT, "weight": "light"},
        body,
    )


def _work_item(project: Project, phase: str) -> None:
    create(
        project,
        "score:work-item",
        f"task-{phase}",
        {
            "title": "Task",
            "phase": phase,
            "kind": "deliver",
            "assignee": "",
            "effort": EFFORT,
            "requirements": ["R1"],
        },
        "## Description\nImplement R1.",
    )


def _assess(project: Project, phase: str) -> phase_progress.PhaseProgress:
    records = project.records()
    model = current_phase_model(phase, records)
    assert model is not None
    return phase_progress.assess(phase_progress.phase_facts(project, records, model))


def test_start_run_and_step_review_are_retired(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    preview = preview_run(project, EFFORT, "p1", "phase")
    with pytest.raises(WorkflowRunError, match="score:run is retired"):
        start_run(project, preview)
    with pytest.raises(WorkflowReviewError, match="score:step-review is retired"):
        record_step_review(
            project,
            phase="p1",
            step="spec",
            artifact=project.resolve("score:phase", "p1"),
            authority="user-approval",
            basis="Approved in the test fixture.",
        )
    with pytest.raises(ValidationError, match="score:acceptance"):
        create(
            project,
            "score:acceptance",
            "acceptance-p1",
            {
                "method": "check",
                "phase": "p1",
                "effort": EFFORT,
                "verify_command": "true",
                "requirement": "R1",
            },
        )


def test_light_spec_and_design_are_ready_and_tasks_need_work_items(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    records = project.records()
    phase = current_phase_model("p1", records)
    assert phase is not None
    assert phase_progress.review_readiness(records, phase, "spec").ready
    assert phase_progress.review_readiness(records, phase, "design").ready
    tasks = phase_progress.review_readiness(records, phase, "tasks")
    assert not tasks.ready
    assert tasks.reason == "tasks review requires work-items"

    _work_item(project, "p1")
    records = project.records()
    phase = current_phase_model("p1", records)
    assert phase is not None
    assert phase_progress.review_readiness(records, phase, "tasks").ready
    progress = _assess(project, "p1")
    assert progress.current == "execute"
    assert progress.reason == "task 'task-p1' is not done"


def test_failed_execution_report_blocks_execute(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    _work_item(project, "p1")
    task = project.resolve("score:work-item", "task-p1")
    project.update(task["id"], record_type="score:work-item", transition="in_progress")
    project.update(task["id"], record_type="score:work-item", transition="done")
    create(
        project,
        "conductor:execution-report",
        task["subject"],
        {
            "work_item": task["subject"],
            "result": "fail",
            "verdict": "fail",
            "revision": "deadbeef",
            "effort": EFFORT,
        },
    )
    progress = _assess(project, "p1")
    assert progress.current == "execute"
    assert "fail" in progress.reason
    assert "verdict" in progress.reason


def test_light_integration_is_not_required(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    for subject in ("task-a", "task-b"):
        create(
            project,
            "score:work-item",
            subject,
            {
                "title": subject,
                "phase": "p1",
                "kind": "deliver",
                "assignee": "",
                "effort": EFFORT,
                "requirements": ["R1"],
            },
            "## Description\nImplement R1.",
        )
    records = project.records()
    phase = current_phase_model("p1", records)
    assert phase is not None
    assert phase_progress.integration_state(records, phase) == "not-required"


def test_first_open_stage_of_a_light_phase_without_work_is_tasks(tmp_path: Path) -> None:
    project = _project(tmp_path)
    _phase(project, "p1", 1)
    progress = _assess(project, "p1")
    assert progress.current == "tasks"
    assert progress.reason == "tasks review requires work-items"
