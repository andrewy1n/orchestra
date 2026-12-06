"""Step reviews are retired. Light phases are ready from the phase body."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from orchestra.canon.project import Project, open_store
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.validation import ValidationError
from orchestra.conductor.phases.progress.phase_progress import review_readiness
from orchestra.conductor.phases.workflow.workflow_review import record_step_review
from orchestra.score.planning.analyze import analyze_phase
from orchestra.score.planning.phase import current_phase_model
from orchestra.score.workflow.workflow_reviews import (
    WorkflowReviewError,
    has_blocking_behavior_question,
    light_phase_fingerprints,
    protected_paths_approval,
    step_readiness,
)


@pytest.fixture()
def project(store_template: Path, tmp_path: Path) -> Project:
    root = tmp_path / "repo"
    shutil.copytree(store_template, root)
    return open_store(root)


def _effort(project: Project, subject: str = "workflow", autonomy: str = "auto-plan") -> str:
    return project.create(
        record_type="score:effort",
        subject=subject,
        payload={"goal": "Workflow", "kind": "deliver", "autonomy": autonomy},
    )["subject"]


def _phase(project: Project, effort: str, subject: str = "phase", *, light: bool = False) -> Record:
    payload: JsonObject = {"title": subject, "ordinal": 1, "effort": effort}
    if light:
        payload["weight"] = "light"
    return project.create(
        record_type="score:phase",
        subject=subject,
        payload=payload,
        body=(
            "## Problem\nMeet the contract.\n"
            "## Requirements\nR1: Preserve the workflow contract.\n"
            "## Approach\nUse the selected design.\n"
            "## Exit criteria\nVerify the result.\n"
            "## Landing\nUse a phase worktree.\n"
        ),
    )


def test_step_review_specification_and_design_cannot_be_created(project: Project) -> None:
    effort = _effort(project)
    phase = _phase(project, effort, light=True)
    for record_type in ("score:specification", "score:design", "score:continuity-question"):
        with pytest.raises(ValidationError, match="is retired"):
            project.create(record_type=record_type, subject="retired", payload={})
    with pytest.raises(WorkflowReviewError, match="score:step-review is retired"):
        record_step_review(
            project,
            phase=phase["subject"],
            step="spec",
            artifact=phase,
            authority="user-approval",
            basis="Approved.",
        )


def test_light_phase_tracks_contract_approach_and_proof_separately(project: Project) -> None:
    effort = _effort(project)
    phase = _phase(project, effort, light=True)
    body = phase.get("body")
    assert isinstance(body, str)
    original = light_phase_fingerprints(body)
    changed_approach = light_phase_fingerprints(
        body.replace("Use the selected design.", "Use another design.")
    )
    changed_operations = light_phase_fingerprints(
        body.replace("Use a phase worktree.", "Use a different worktree.")
    )

    assert changed_approach.contract == original.contract
    assert changed_approach.approach != original.approach
    assert changed_approach.proof == original.proof
    assert changed_operations == original


def test_light_review_readiness_does_not_need_a_step_review(project: Project) -> None:
    effort = _effort(project, autonomy="gated")
    _phase(project, effort, light=True)
    records = project.records()
    phase = current_phase_model("phase", records)
    assert phase is not None
    assert review_readiness(records, phase, "spec").ready
    assert review_readiness(records, phase, "design").ready
    tasks = review_readiness(records, phase, "tasks")
    assert not tasks.ready
    assert tasks.reason == "tasks review requires work-items"
    assert step_readiness(records, "phase", "spec").status == "missing"
    assert has_blocking_behavior_question(records, "phase") is False
    assert protected_paths_approval(records, "phase").state == "missing"


def test_light_plan_analysis_requires_a_work_item_and_not_an_acceptance(project: Project) -> None:
    effort = _effort(project)
    _phase(project, effort, light=True)
    report = analyze_phase(project.records(), "phase")
    assert {finding.code for finding in report.findings} == {"requirement-no-work-item"}

    project.create(
        record_type="score:work-item",
        subject="task-a",
        payload={
            "title": "Implement workflow",
            "phase": "phase",
            "kind": "deliver",
            "assignee": "",
            "effort": effort,
            "requirements": ["R1"],
        },
        body="## Description\nImplement the approved workflow.",
    )
    covered = analyze_phase(project.records(), "phase")
    assert "requirement-no-work-item" not in {finding.code for finding in covered.findings}
    assert "requirement-no-acceptance" not in {finding.code for finding in covered.findings}
