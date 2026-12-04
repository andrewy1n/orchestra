from __future__ import annotations

import pytest

from orchestra.canon.errors import RecordShapeError
from orchestra.canon.types import JsonObject, Record
from orchestra.tuner.evidence.records import read_check_run


def _run(extra: JsonObject) -> Record:
    payload: JsonObject = {
        "criterion_id": "<acc>",
        "revision": "abc",
        "result": "pass",
        "effort": "e",
        "method": "check",
        "signed_by": "",
        **extra,
    }
    return {
        "id": "<run>",
        "record_type": "tuner:check-run",
        "subject": "run",
        "payload": payload,
        "lifecycle_state": "active",
        "relationships": {},
        "revision": "r1",
        "recorded_at": "2026-11-01T00:00:00Z",
    }


@pytest.mark.parametrize(
    ("payload", "expected"),
    [({"requirement": "R2"}, "R2"), ({}, None)],
)
def test_check_run_carries_the_requirement_name(payload: JsonObject, expected: str | None) -> None:
    assert read_check_run(_run(payload)).requirement == expected


def test_check_run_rejects_a_requirement_that_is_not_text() -> None:
    with pytest.raises(RecordShapeError, match="requirement"):
        read_check_run(_run({"requirement": 2}))
