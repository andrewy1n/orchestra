from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from canon_support import SCHEMA_PATH, create, make_project, seed_effort

from orchestra.canon.lifecycle import LIFECYCLES
from orchestra.canon.project import Project
from orchestra.canon.validation import ValidationError
from orchestra.score.lookups import acceptances_of


@pytest.fixture
def project(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("CANON_SCHEMA_PATH", SCHEMA_PATH)
    project = make_project(tmp_path / "store")
    seed_effort(project)
    return project


def _work_item(project: Project) -> None:
    create(
        project,
        "score:work-item",
        "p1-impl",
        {
            "title": "impl",
            "phase": "p1",
            "kind": "deliver",
            "assignee": "agent",
            "effort": "alpha",
            "requirements": ["R1", "R2"],
        },
        "## Description\n\nR1: First.\nR2: Second.\n",
    )


def test_retirable_lifecycle_allows_retired_and_superseded_from_active():
    assert "retirable" in LIFECYCLES
    lifecycle = LIFECYCLES["retirable"]
    assert lifecycle.initial == "active"
    assert lifecycle.allows("active", "retired")
    assert lifecycle.allows("active", "superseded")
    assert not lifecycle.allows("retired", "active")
    assert not lifecycle.allows("retired", "superseded")


def test_acceptance_create_is_refused(project: Project) -> None:
    with pytest.raises(ValidationError, match="is retired") as caught:
        create(
            project,
            "score:acceptance",
            "p1-impl",
            {
                "criterion": "c",
                "method": "check",
                "phase": "p1",
                "effort": "alpha",
                "verify_command": "true",
            },
        )
    assert caught.value.code == "retired_type"
    assert project.list("score:acceptance") == []


def test_work_item_requirements_leave_the_acceptance_gate_empty(project: Project) -> None:
    _work_item(project)
    assert project.validate() == []
    records = project.records()
    work_items = [record for record in records if record["record_type"] == "score:work-item"]
    item = work_items[0]
    assert acceptances_of("p1", item, work_items, project.list("score:acceptance")) == []
    assert item["payload"]["requirements"] == ["R1", "R2"]
