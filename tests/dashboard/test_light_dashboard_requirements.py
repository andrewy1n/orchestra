from __future__ import annotations

import itertools

from orchestra.canon.types import JsonObject, Record
from orchestra.views.read.phase import PhaseEvidence, phase_evidence

_CLOCK = itertools.count()
_BODY = "## Requirements\n\nR1: First behavior.\nR2: Second behavior.\n"


def _record(
    record_type: str, subject: str, payload: JsonObject, body: str = "", state: str = "active"
) -> Record:
    n = next(_CLOCK)
    return {
        "id": f"<{record_type}:{subject}-{n}>",
        "record_type": record_type,
        "subject": subject,
        "payload": payload,
        "lifecycle_state": state,
        "relationships": {},
        "revision": f"r{n}",
        "recorded_at": f"2026-11-01T00:00:{n:02d}+00:00",
        "body": body,
    }


def _phase_payload(weight: str) -> JsonObject:
    return {"title": "P", "ordinal": 1, "effort": "e", "weight": weight}


def _evidence(phase_record: Record, results: list[str]) -> PhaseEvidence | None:
    checks = [
        _record(
            "tuner:check-run",
            "a",
            {
                "criterion_id": "R1",
                "result": result,
                "revision": "abc",
                "effort": "e",
                "phase": "p",
                "method": "check",
                "signed_by": "",
            },
            state="recorded",
        )
        for result in results
    ]
    return phase_evidence("p", "e", [], [], [], [], [], checks, [], [], [], [phase_record])


def test_light_phase_requirements_come_from_the_phase_body() -> None:
    phase = _record("score:phase", "p", _phase_payload("light"), _BODY, "in_progress")
    evidence = _evidence(phase, ["pass"])
    assert evidence is not None
    rows = {row.id: row for row in evidence.requirements}
    assert {rid: row.text for rid, row in rows.items()} == {
        "R1": "First behavior.",
        "R2": "Second behavior.",
    }
    assert {row.status for row in rows.values()} == {"unverified"}


def test_light_phase_failing_multi_requirement_check_fails_each_listed_id() -> None:
    phase = _record("score:phase", "p", _phase_payload("light"), _BODY, "in_progress")
    evidence = _evidence(phase, ["fail"])
    assert evidence is not None
    assert {row.status for row in evidence.requirements} == {"unverified"}


def test_full_phase_without_a_specification_has_no_evidence() -> None:
    phase = _record("score:phase", "p", _phase_payload("full"), _BODY, "in_progress")
    assert _evidence(phase, ["pass"]) is None


def test_light_phase_multi_requirement_check_is_attached_to_each_listed_row() -> None:
    phase = _record("score:phase", "p", _phase_payload("light"), _BODY, "in_progress")
    evidence = _evidence(phase, ["pass"])
    assert evidence is not None
    attached = {row.id: row.latest_check for row in evidence.requirements}
    assert attached == {"R1": None, "R2": None}


def test_one_task_listing_a_requirement_twice_is_traced_once() -> None:
    phase = _record("score:phase", "p", _phase_payload("light"), _BODY, "in_progress")
    task = _record(
        "score:work-item",
        "t",
        {
            "title": "t",
            "assignee": "",
            "phase": "p",
            "effort": "e",
            "requirements": ["R1", "R1"],
        },
        state="planned",
    )
    evidence = phase_evidence("p", "e", [], [], [], [task], [], [], [], [], [], [phase])
    assert evidence is not None
    assert next(row.tasks for row in evidence.requirements if row.id == "R1") == 1


def test_light_phase_ignores_an_old_active_specification() -> None:
    phase = _record("score:phase", "p", _phase_payload("light"), _BODY, "in_progress")
    evidence = phase_evidence("p", "e", [], [], [], [], [], [], [], [], [], [phase])
    assert evidence is not None
    assert [row.id for row in evidence.requirements] == ["R1", "R2"]
