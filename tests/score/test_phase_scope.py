from __future__ import annotations

import pytest

from orchestra.canon.types import JsonObject, Record
from orchestra.score.facts.work_item_facts import task_plan, tasks_by_requirement
from orchestra.score.lookups import live_work_items
from orchestra.score.planning.scope import (
    design_decisions,
    records_for_phase,
    spec_requirements,
    spec_weight,
)
from orchestra.views.read.task import task_rows


def _record(subject: str, payload: JsonObject, state: str = "active", n: int = 0) -> Record:
    return {
        "id": f"<{subject}>",
        "record_type": "score:work-item",
        "subject": subject,
        "payload": {"title": subject, "assignee": "", "effort": "e", "phase": "", **payload},
        "lifecycle_state": state,
        "relationships": {},
        "revision": f"r{n}",
        "recorded_at": f"2026-11-01T00:00:{n:02d}+00:00",
    }


def test_records_for_phase_keeps_matching_phase_and_effort() -> None:
    records = [
        _record("a", {"phase": "p", "effort": "e"}),
        _record("b", {"phase": "p", "effort": "other"}),
        _record("c", {"phase": "q", "effort": "e"}),
    ]
    assert [r["subject"] for r in records_for_phase(records, "p", "e")] == ["a"]


@pytest.mark.parametrize("phase", ["", None])
def test_live_work_items_finds_incidental_work(phase: str | None) -> None:
    incidental = _record("incidental", {}, "planned")
    planned = _record("planned", {"phase": "p"}, "planned")

    assert live_work_items(phase, [incidental, planned]) == [incidental]


def test_records_for_phase_accepts_a_record_without_effort() -> None:
    records = [
        _record("a", {"phase": "p", "effort": ""}),
        _record("b", {"phase": "p", "effort": ""}),
    ]
    assert [r["subject"] for r in records_for_phase(records, "p", "e")] == ["a", "b"]


@pytest.mark.parametrize("state", ["superseded", "retracted", "withdrawn"])
def test_records_for_phase_drops_inactive_records(state: str) -> None:
    records = [_record("a", {"phase": "p"}, state), _record("b", {"phase": "p"}, "done")]
    assert [r["subject"] for r in records_for_phase(records, "p", "e")] == ["b"]


@pytest.mark.parametrize(
    ("payload", "expected"),
    [({"weight": "light"}, "light"), ({"weight": "full"}, "full"), ({}, ""), ({"weight": 3}, "")],
)
def test_spec_weight_reads_the_weight_text(payload: JsonObject, expected: str) -> None:
    assert spec_weight(_record("s", payload)) == expected


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ({"decisions": ["d-one", "d-two"]}, ("d-one", "d-two")),
        ({"decisions": ["d-one", 4, "d-two"]}, ("d-one", "d-two")),
        ({"decisions": "d-one"}, ()),
        ({}, ()),
    ],
)
def test_design_decisions_lists_decision_subjects(
    payload: JsonObject, expected: tuple[str, ...]
) -> None:
    assert design_decisions(_record("d", payload)) == expected


def test_task_plan_keeps_no_phase_as_none() -> None:
    assert task_plan(_record("bare", {})).phase is None
    assert task_plan(_record("named", {"phase": "p"})).phase == "p"


def _planned(subject: str, phase: str) -> Record:
    record = _record(
        subject,
        {"phase": phase, "size": "S", "estimate_minutes": 8},
        "planned",
    )
    record["derived"] = {"wave": 1, "ready": True}
    return record


def test_no_phase_wave_groups_under_the_owner_none() -> None:
    bare = _planned("bare", "")
    sibling = _planned("sibling", "")
    named = _planned("named", "p")

    assert task_plan(bare).phase is None
    rows = {row.subject: row for row in task_rows([bare, sibling, named])}
    assert rows["bare"].executor == "subagent"
    assert rows["sibling"].executor == "subagent"
    assert rows["named"].executor == "inline"


def test_tasks_by_requirement_groups_phase_tasks_once_per_requirement() -> None:
    first = _record("a", {"phase": "p", "requirements": ["R1", "R1", "R2"]}, "planned")
    second = _record("b", {"phase": "p", "requirements": ["R1"]}, "done")
    grouped = tasks_by_requirement([first, second], "p")
    assert {key: [r["subject"] for r in value] for key, value in grouped.items()} == {
        "R1": ["a", "b"],
        "R2": ["a"],
    }


def test_tasks_by_requirement_skips_superseded_other_phase_and_unlisted_tasks() -> None:
    tasks = [
        _record("old", {"phase": "p", "requirements": ["R1"]}, "superseded"),
        _record("elsewhere", {"phase": "q", "requirements": ["R1"]}, "planned"),
        _record("bare", {"phase": "p"}, "planned"),
        _record("kept", {"phase": "p", "requirements": ["R3"]}, "withdrawn"),
    ]
    grouped = tasks_by_requirement(tasks, "p")
    assert {key: [r["subject"] for r in value] for key, value in grouped.items()} == {
        "R3": ["kept"]
    }


@pytest.mark.parametrize(
    ("payload", "expected"),
    [({"requirements": ["R1", 2, "R2"]}, ("R1", "R2")), ({"requirements": "R1"}, ()), ({}, ())],
)
def test_spec_requirements_lists_requirement_ids(
    payload: JsonObject, expected: tuple[str, ...]
) -> None:
    assert spec_requirements(_record("s", payload)) == expected
