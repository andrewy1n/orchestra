from __future__ import annotations

import pytest

from orchestra.canon.errors import StoreError
from orchestra.canon.types import JsonObject, Record
from orchestra.score.planning.milestone import (
    MilestoneFacts,
    PhaseOutcome,
    milestone_facts,
    milestone_goal,
    milestone_state,
    phase_outcome,
)


def _milestone(subject: str, payload: JsonObject) -> Record:
    return {
        "id": f"<score:milestone:{subject}>",
        "record_type": "score:milestone",
        "subject": subject,
        "payload": payload,
        "lifecycle_state": "planned",
        "relationships": {},
        "revision": "r1",
        "recorded_at": "2026-11-01T00:00:00Z",
    }


def test_milestone_facts_read_title_and_ordinal() -> None:
    record = _milestone("m-one", {"title": "First", "ordinal": 3})
    assert milestone_facts(record) == MilestoneFacts(
        id="<score:milestone:m-one>", subject="m-one", title="First", ordinal=3
    )


@pytest.mark.parametrize("payload", [{}, {"title": ""}, {"title": 7}])
def test_milestone_facts_title_falls_back_to_subject(payload: JsonObject) -> None:
    assert milestone_facts(_milestone("m-one", payload)).title == "m-one"


@pytest.mark.parametrize("payload", [{}, {"ordinal": "2"}, {"ordinal": True}])
def test_milestone_facts_ordinal_defaults_to_zero(payload: JsonObject) -> None:
    assert milestone_facts(_milestone("m-one", payload)).ordinal == 0


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        ([], "planned"),
        (["planned", "planned"], "planned"),
        (["planned", "in_progress", "done"], "in_progress"),
        (["done", "done"], "done"),
        (["done", "planned"], "planned"),
        (["done"], "done"),
    ],
)
def test_milestone_state_follows_member_phase_states(states: list[str], expected: str) -> None:
    assert milestone_state(states) == expected


def test_milestone_goal_prefers_the_settled_heading() -> None:
    body = (
        "## Goal\n\nCarry the milestone purpose.\n\n"
        "## Outcome\n\nSchema still stores this heading.\n\n"
        "## Exit criteria\n\n- Ships.\n"
    )
    assert milestone_goal(body) == "Carry the milestone purpose."


def test_milestone_goal_rejects_the_old_heading() -> None:
    body = "## Outcome\n\nShip the thing.\n\n## Exit criteria\n\n- Ships.\n"
    with pytest.raises(StoreError, match="missing required section ## Goal"):
        milestone_goal(body)


def test_phase_outcome_stays_the_delivery_result_when_goal_is_present() -> None:
    body = (
        "## Goal\n\nCarry the milestone purpose.\n\n"
        "## Outcome\n\n### Landed\n\n- work\n\n### Deviations\n\n- none\n\n"
        "### Deferred\n\n- later\n\n### Met exit criteria\n\n- ships\n"
    )
    assert phase_outcome(body) == PhaseOutcome(
        landed="- work",
        deviations="- none",
        deferred="- later",
        met_exit_criteria="- ships",
    )
