from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
from canon_support import create, make_project
from record_readers.plant import plant

from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.phases.progress.attention import gate_rows
from orchestra.conductor.phases.progress.effort_status import effort_statuses
from orchestra.score.workflow.workflow_blockers import (
    WorkflowBlockerError,
    human_gates,
    open_blocking_questions,
    open_plan_reviews,
    phase_blockers,
)
from orchestra.score.workflow.workflow_reviews import has_blocking_behavior_question
from orchestra.views import render as views

EFFORT = "alpha"
OTHER = "beta"
SETTLED = ("done", "withdrawn")
OPEN_PHASE_STATES = ("planned", "in_progress")


@pytest.fixture
def project(tmp_path: Path) -> Project:
    store = make_project(tmp_path)
    for effort in (EFFORT, OTHER):
        create(store, "score:effort", effort, {"goal": f"Goal {effort}", "kind": "deliver"})
    return store


def _phase(project: Project, slug: str, ordinal: int, state: str, effort: str = EFFORT) -> None:
    record = create(
        project, "score:phase", slug, {"title": slug, "ordinal": ordinal, "effort": effort}
    )
    path = {
        "planned": (),
        "in_progress": ("in_progress",),
        "done": ("in_progress", "done"),
        "withdrawn": ("withdrawn",),
    }[state]
    for step in path:
        record = project.update(record["id"], transition=step)


def _question(
    project: Project,
    *,
    phase: str | None = None,
    scope: str = "all",
    blocking: bool = True,
    effort: str = EFFORT,
) -> Record:
    payload: JsonObject = {"owner": "me", "scope": scope, "blocking": blocking}
    if phase is not None:
        payload["phase"] = phase
    return plant(project, "score:continuity-question", effort, payload)


def _records(project: Project) -> list[Record]:
    return views.load_records(project)


def _gate_ids(project: Project) -> list[str]:
    return [gate.record["id"] for gate in human_gates(_records(project))]


@pytest.mark.parametrize("state", SETTLED)
def test_question_of_a_settled_phase_is_not_a_gate_or_blocker(project: Project, state: str) -> None:
    _phase(project, "old", 1, state)
    _phase(project, "next", 2, "planned")
    _question(project, phase="old")

    records = _records(project)
    assert human_gates(records) == []
    assert open_blocking_questions(records) == []
    assert phase_blockers(records, "old") == []
    assert phase_blockers(records, "next") == []


@pytest.mark.parametrize("state", SETTLED)
def test_non_blocking_question_of_a_settled_phase_is_not_a_gate(
    project: Project, state: str
) -> None:
    _phase(project, "old", 1, state)
    _question(project, phase="old", blocking=False)

    assert human_gates(_records(project)) == []


@pytest.mark.parametrize("state", SETTLED)
def test_plan_review_of_a_settled_phase_is_not_open(project: Project, state: str) -> None:
    _phase(project, "old", 1, state)
    _question(project, scope="plan-review:old")

    records = _records(project)
    assert open_plan_reviews(records, ("old",)) == []
    assert human_gates(records) == []
    assert phase_blockers(records, "old") == []


@pytest.mark.parametrize("state", OPEN_PHASE_STATES)
def test_question_of_an_open_phase_still_gates_and_blocks(project: Project, state: str) -> None:
    _phase(project, "live", 1, state)
    question = _question(project, phase="live")

    records = _records(project)
    assert _gate_ids(project) == [question["id"]]
    assert [item["id"] for item in open_blocking_questions(records)] == [question["id"]]
    assert [blocker.record["id"] for blocker in phase_blockers(records, "live")] == [question["id"]]


@pytest.mark.parametrize("state", OPEN_PHASE_STATES)
def test_plan_review_of_an_open_phase_is_still_open(project: Project, state: str) -> None:
    _phase(project, "live", 1, state)
    question = _question(project, scope="plan-review:live")

    records = _records(project)
    assert [item["id"] for item in open_plan_reviews(records, ("live",))] == [question["id"]]
    assert _gate_ids(project) == [question["id"]]


def test_question_without_a_phase_still_gates_and_blocks_the_effort(project: Project) -> None:
    _phase(project, "old", 1, "done")
    _phase(project, "next", 2, "planned")
    question = _question(project)

    records = _records(project)
    assert _gate_ids(project) == [question["id"]]
    assert [item["id"] for item in open_blocking_questions(records)] == [question["id"]]
    assert [blocker.record["id"] for blocker in phase_blockers(records, "next")] == [question["id"]]


def test_settled_question_leaves_other_open_questions_in_place(project: Project) -> None:
    _phase(project, "old", 1, "done")
    _phase(project, "live", 2, "in_progress")
    _question(project, phase="old")
    kept = _question(project, phase="live")

    assert _gate_ids(project) == [kept["id"]]


def test_question_naming_an_unknown_phase_still_fails(project: Project) -> None:
    _phase(project, "live", 1, "in_progress")
    held: Record = {
        "id": "held-question",
        "record_type": "score:continuity-question",
        "subject": EFFORT,
        "payload": {"owner": "me", "scope": "all", "blocking": True, "phase": "ghost"},
        "lifecycle_state": "open",
        "relationships": {},
        "revision": "held",
        "recorded_at": "2026-11-01T00:00:00+00:00",
    }

    with pytest.raises(WorkflowBlockerError, match="another effort or no phase"):
        phase_blockers([*_records(project), held], "live")


def test_question_naming_a_phase_of_another_effort_still_fails(project: Project) -> None:
    _phase(project, "live", 1, "in_progress")
    _phase(project, "foreign", 1, "done", effort=OTHER)
    _question(project, phase="foreign")

    assert [gate.record["subject"] for gate in human_gates(_records(project))] == [EFFORT]
    with pytest.raises(WorkflowBlockerError, match="another effort or no phase"):
        phase_blockers(_records(project), "live")


def test_gate_rows_leave_out_a_settled_question(project: Project) -> None:
    _phase(project, "old", 1, "done")
    _phase(project, "live", 2, "in_progress")
    _question(project, phase="old")
    kept = _question(project, phase="live")

    assert [row.record_id for row in gate_rows(_records(project), EFFORT)] == [kept["id"]]


def test_a_settled_question_does_not_keep_an_effort_from_going_dormant(project: Project) -> None:
    _phase(project, "old", 1, "withdrawn")
    _question(project, phase="old")
    later = datetime(2100, 1, 1, tzinfo=timezone.utc)

    assert effort_statuses(_records(project), later)[EFFORT] == "dormant"


def test_an_open_phase_question_keeps_an_effort_live(project: Project) -> None:
    _phase(project, "live", 1, "in_progress")
    _question(project, phase="live")
    later = datetime(2100, 1, 1, tzinfo=timezone.utc)

    assert effort_statuses(_records(project), later)[EFFORT] == "live"


def test_handoff_leaves_out_a_settled_question_and_keeps_an_open_one(project: Project) -> None:
    _phase(project, "old", 1, "done")
    _phase(project, "live", 2, "in_progress")
    settled = _question(project, phase="old")
    kept = _question(project, phase="live")
    records = _records(project)

    text = views.render_view(views.VIEWS["handoff"], records)

    assert kept["id"] in text
    assert settled["id"] not in text


@pytest.mark.parametrize(
    ("state", "blocks"),
    [("planned", True), ("in_progress", True), ("done", False), ("withdrawn", False)],
)
def test_behavior_question_blocks_review_only_while_its_phase_is_open(
    project: Project, state: str, blocks: bool
) -> None:
    _phase(project, "target", 1, state)
    _question(project, phase="target", scope="behavior")

    assert has_blocking_behavior_question(_records(project), "target") is blocks
