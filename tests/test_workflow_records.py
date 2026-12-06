from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from conftest import copy_store

from orchestra.canon.project import Project, open_store
from orchestra.canon.types import get_object
from orchestra.canon.validation import ValidationError


@pytest.fixture()
def project(store_template: Path, tmp_path: Path) -> Project:
    root = copy_store(store_template)
    target = tmp_path / "repo"
    shutil.copytree(root, target, dirs_exist_ok=True)
    shutil.rmtree(root)
    return open_store(target)


def _effort(project: Project, subject: str) -> str:
    return project.create(
        record_type="score:effort",
        subject=subject,
        payload={"goal": "Workflow", "kind": "deliver"},
    )["subject"]


def _phase(project: Project, effort: str, subject: str) -> str:
    return project.create(
        record_type="score:phase",
        subject=subject,
        payload={"title": subject, "ordinal": 1, "effort": effort},
        body="## Problem\nNeed workflow records.\n## Approach\nAdd them.\n## Exit criteria\nResume a run.",
    )["subject"]


def test_retired_workflow_records_cannot_be_created(project: Project) -> None:
    effort = _effort(project, "workflow")
    phase = _phase(project, effort, "playbooks")
    legacy_task = project.create(
        record_type="score:work-item",
        subject="legacy-task",
        payload={
            "title": "Existing task",
            "kind": "deliver",
            "assignee": "parent",
            "effort": effort,
            "phase": phase,
        },
        body="## Description\nExisting work item.",
    )
    assert "source_reviews" not in legacy_task["payload"]
    for record_type in ("score:acceptance", "score:step-review", "score:run"):
        with pytest.raises(ValidationError, match="is retired"):
            project.create(record_type=record_type, subject="retired", payload={})


def test_step_review_for_another_effort_is_retired(project: Project) -> None:
    effort = _effort(project, "workflow-a")
    _effort(project, "workflow-b")
    _phase(project, effort, "phase-a")
    with pytest.raises(ValidationError, match="score:step-review"):
        project.create(
            record_type="score:step-review",
            subject="bad-review",
            payload={},
        )


def test_workflow_schemas_expose_optional_progress_fields(project: Project) -> None:
    schemas = project.schemas()

    score_types = get_object(schemas.modules["score"], "types")
    assert score_types is not None
    assert "step-review" in score_types
    assert "run" in score_types
    assert "source_reviews" in schemas.types["score:work-item"].fields
    assert "phase" in schemas.types["tuner:finding"].fields
