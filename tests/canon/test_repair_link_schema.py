from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from canon_support import create, make_project, seed_effort

from orchestra.canon.project import Project
from orchestra.canon.validation import ValidationError

SCHEMA = (
    Path(__file__).resolve().parent.parent.parent / "orchestra/conductor/schemas/conductor.json"
)
CAUSES = ["spec-gap", "verification-miss", "requirement-change"]
OUTCOMES = ["repaired", "partial", "stalled", "contract-contradiction", "resolved"]


@pytest.fixture
def project(tmp_path: Path) -> Project:
    opened = make_project(tmp_path)
    seed_effort(opened)
    return opened


def _repair_pass(
    project: Project,
    subject: str = "fix-1",
    *,
    outcome: str = "repaired",
    phase: str = "p1",
) -> None:
    create(
        project,
        "conductor:repair-pass",
        subject,
        {
            "phase": phase,
            "effort": "alpha",
            "round": 1,
            "base_revision": "a" * 40,
            "result_revision": "b" * 40,
            "lanes": ["lane-1"],
            "failure_fingerprints": ["fp-1"],
            "outcome": outcome,
        },
    )


def test_repair_link_create_is_refused(project: Project) -> None:
    with pytest.raises(ValidationError, match="is retired") as caught:
        create(
            project,
            "conductor:repair-link",
            "fix-1",
            {"fix": "fix: repair x", "cause": "spec-gap", "phase": "p1", "effort": "alpha"},
        )
    assert caught.value.code == "retired_type"
    assert project.list("conductor:repair-link") == []


def test_repair_pass_names_phase_effort_and_outcome(project: Project) -> None:
    _repair_pass(project, outcome="partial")
    assert project.validate() == []
    record = project.list("conductor:repair-pass")[0]["payload"]
    assert record["phase"] == "p1"
    assert record["effort"] == "alpha"
    assert record["outcome"] == "partial"


def test_repair_link_stays_an_event_in_the_schema() -> None:
    types = json.loads(SCHEMA.read_text())["types"]
    assert types.get("repair-link", {}).get("lifecycle") == "event"


def test_repair_link_cause_enum_is_unchanged() -> None:
    fields = json.loads(SCHEMA.read_text())["types"].get("repair-link", {}).get("fields", {})
    assert set(fields.get("cause", {}).get("enum", [])) == {*CAUSES, "no-phase"}


@pytest.mark.parametrize("outcome", OUTCOMES)
def test_repair_pass_accepts_each_outcome(project: Project, outcome: str) -> None:
    _repair_pass(project, subject=outcome, outcome=outcome)
    assert project.validate() == []


def test_repair_pass_rejects_an_unknown_outcome(project: Project) -> None:
    with pytest.raises(ValidationError, match="outcome"):
        _repair_pass(project, outcome="bad-luck")


def test_repair_pass_rejects_an_unknown_phase(project: Project) -> None:
    with pytest.raises(ValidationError, match="phase"):
        _repair_pass(project, phase="no-such-phase")
