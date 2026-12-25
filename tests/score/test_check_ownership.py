from __future__ import annotations

import pytest

from orchestra.canon.types import JsonObject, Record
from orchestra.score.lookups import WorkItemOwners, acceptances_of, owning_work_item
from orchestra.views.read.task import belongs


def _record(record_id: str, kind: str, subject: str, state: str, payload: JsonObject) -> Record:
    return {
        "id": record_id,
        "record_type": kind,
        "subject": subject,
        "lifecycle_state": state,
        "relationships": {},
        "revision": record_id,
        "recorded_at": "2026-01-01T00:00:00Z",
        "payload": payload,
    }


@pytest.mark.parametrize(
    ("subject", "expected"),
    [("a", 0), ("a-run", 0), ("a-", 2), ("a--b", 2), ("ab", None)],
)
def test_check_ownership(subject: str, expected: int | None) -> None:
    tasks = [
        _record(
            str(index),
            "score:work-item",
            name,
            "done",
            {"title": name, "phase": "build", "effort": "alpha", "assignee": ""},
        )
        for index, name in enumerate(("a", "a", "a-"))
    ]
    acceptance = _record(
        "acceptance",
        "score:acceptance",
        subject,
        "active",
        {"phase": "build", "effort": "alpha", "method": "tdd", "verify_command": "true"},
    )
    owners = WorkItemOwners(tasks)
    assert owning_work_item(subject, tasks) is (None if expected is None else tasks[expected])
    for index, task in enumerate(tasks):
        assert owners.owns(subject, task) == (index == expected)
        assert belongs(acceptance, task, owners) == (index == expected)
        assert acceptances_of("build", task, tasks, [acceptance]) == (
            [acceptance] if index == expected else []
        )
