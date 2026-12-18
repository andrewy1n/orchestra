from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from orchestra.canon.errors import RecordShapeError
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.score.lookups import current_work_item
from orchestra.score.planning.work_item import WorkItem, read_work_item


def _valid(**overrides: JsonValue) -> JsonObject:
    return {
        "title": "Task",
        "assignee": "",
        "phase": "landing",
        "effort": "code-quality",
        **overrides,
    }


def _record(
    record_id: str,
    *,
    subject: str = "task",
    state: str = "in_progress",
    recorded_at: str = "2026-01-01T00:00:00Z",
    payload: JsonObject | None = None,
    corrects: list[str] | None = None,
    record_type: str = "score:work-item",
) -> Record:
    return {
        "id": record_id,
        "record_type": record_type,
        "subject": subject,
        "payload": payload if payload is not None else _valid(),
        "lifecycle_state": state,
        "relationships": {"corrects": corrects} if corrects else {},
        "revision": f"rev-{record_id}",
        "recorded_at": recorded_at,
    }


def test_r14_read_work_item_exposes_payload_fields() -> None:
    record = _record(
        "wi-1",
        payload=_valid(write_root="/work/tree", requirements=["R1", "R2"]),
    )

    item = read_work_item(record)

    assert item == WorkItem(
        id="wi-1",
        subject="task",
        lifecycle_state="in_progress",
        title="Task",
        assignee="",
        effort="code-quality",
        phase="landing",
        kind=None,
        executor=None,
        requirements=("R1", "R2"),
        touches=(),
        decisions=(),
        source_reviews=(),
        depends_on=(),
        size=None,
        estimate_minutes=None,
        profile=None,
        needs=(),
        attempts=0,
        write_root="/work/tree",
        dispatch_id=None,
        dispatch_started_at=None,
        record=record,
    )


def test_r14_read_work_item_reads_absent_write_root_and_requirements_as_empty() -> None:
    item = read_work_item(_record("wi-1", payload=_valid()))

    assert item.write_root == ""
    assert item.requirements == ()


@pytest.mark.parametrize("executor", ["inline", "subagent"])
def test_read_work_item_reads_a_written_executor(executor: str) -> None:
    assert read_work_item(_record("wi-1", payload=_valid(executor=executor))).executor == executor


def test_read_work_item_reads_an_absent_executor_as_no_override() -> None:
    assert read_work_item(_record("wi-1")).executor is None


@pytest.mark.parametrize("executor", ["", "parallel"])
def test_read_work_item_refuses_an_executor_that_is_not_one(executor: str) -> None:
    with pytest.raises(RecordShapeError) as raised:
        read_work_item(_record("wi-1", payload=_valid(executor=executor)))

    assert (raised.value.record_id, raised.value.field) == ("wi-1", "executor")


def test_read_work_item_reads_empty_requirements_and_present_size_and_estimate() -> None:
    item = read_work_item(
        _record("wi-1", payload=_valid(requirements=[], size="S", estimate_minutes=0))
    )

    assert item.requirements == ()
    assert item.size == "S"
    assert item.estimate_minutes == 0


@pytest.mark.parametrize("size", ["", "XXL"])
def test_read_work_item_refuses_a_size_that_is_not_a_size(size: str) -> None:
    with pytest.raises(RecordShapeError) as raised:
        read_work_item(_record("bad-size", payload=_valid(size=size)))

    assert (raised.value.record_id, raised.value.field) == ("bad-size", "size")


def test_an_absent_size_dispatches_at_the_legacy_size() -> None:
    assert read_work_item(_record("unsized")).dispatch_size() == "M"


def test_r14_read_work_item_rejects_an_absent_phase() -> None:
    payload = _valid()
    del payload["phase"]

    with pytest.raises(RecordShapeError, match="phase"):
        read_work_item(_record("wi-1", payload=payload))


def test_r14_read_work_item_reads_an_empty_phase_as_none() -> None:
    item = read_work_item(_record("wi-1", payload=_valid(phase="")))

    assert item.phase is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("title", None),
        ("assignee", 3),
        ("phase", None),
        ("phase", 3),
        ("effort", None),
        ("effort", ["x"]),
        ("executor", "worker"),
        ("executor", None),
        ("write_root", ["x"]),
        ("requirements", "R1"),
        ("requirements", ["R1", 2, None]),
    ],
)
def test_r14_read_work_item_raises_naming_the_record_and_field(
    field: str, value: JsonValue
) -> None:
    with pytest.raises(RecordShapeError) as raised:
        read_work_item(_record("wi-1", payload=_valid(**{field: value})))

    assert raised.value.record_id == "wi-1"
    assert raised.value.field == field
    assert "wi-1" in str(raised.value)
    assert field in str(raised.value)


@pytest.mark.parametrize("field", ["title", "assignee", "effort", "phase"])
def test_r14_read_work_item_raises_for_a_missing_required_field(field: str) -> None:
    payload = _valid()
    del payload[field]

    with pytest.raises(RecordShapeError) as raised:
        read_work_item(_record("wi-1", payload=payload))

    assert raised.value.field == field


def test_r14_current_work_item_raises_for_a_malformed_current_version() -> None:
    with pytest.raises(RecordShapeError):
        current_work_item("task", [_record("wi-1", payload=_valid(effort=1))])


def test_r14_work_item_is_frozen() -> None:
    item = read_work_item(_record("wi-1"))

    with pytest.raises(FrozenInstanceError):
        item.phase = "other"  # pyright: ignore[reportAttributeAccessIssue] -- frozen dataclass assignment is the behavior under test


def test_r14_current_work_item_skips_superseded_version() -> None:
    superseded = _record("wi-old", state="superseded", recorded_at="2026-03-01T00:00:00Z")
    current = _record("wi-new", recorded_at="2026-02-01T00:00:00Z")

    found = current_work_item("task", [superseded, current])

    assert found is not None
    assert found.id == "wi-new"


def test_r14_current_work_item_skips_corrected_version() -> None:
    corrected = _record("wi-bad", recorded_at="2026-03-01T00:00:00Z")
    correction = _record("wi-fix", recorded_at="2026-02-01T00:00:00Z", corrects=["wi-bad"])

    found = current_work_item("task", [corrected, correction])

    assert found is not None
    assert found.id == "wi-fix"


def test_r14_current_work_item_picks_latest_recorded_at() -> None:
    older = _record("wi-z", recorded_at="2026-01-01T00:00:00Z")
    newer = _record("wi-a", recorded_at="2026-02-01T00:00:00Z")

    found = current_work_item("task", [newer, older])

    assert found is not None
    assert found.id == "wi-a"


def test_r14_current_work_item_breaks_recorded_at_tie_by_id() -> None:
    first = _record("wi-a")
    second = _record("wi-b")

    found = current_work_item("task", [second, first])

    assert found is not None
    assert found.id == "wi-b"


def test_r14_current_work_item_with_superseded_corrected_and_current_versions() -> None:
    superseded = _record("wi-1", state="superseded", recorded_at="2026-01-01T00:00:00Z")
    corrected = _record("wi-2", recorded_at="2026-02-01T00:00:00Z")
    correction = _record(
        "wi-3",
        recorded_at="2026-03-01T00:00:00Z",
        corrects=["wi-2"],
    )
    later_superseded = _record("wi-4", state="superseded", recorded_at="2026-04-01T00:00:00Z")

    found = current_work_item("task", [superseded, corrected, correction, later_superseded])

    assert found is not None
    assert found.id == "wi-3"
    assert found.phase == "landing"


def test_r14_current_work_item_ignores_other_subjects_and_types() -> None:
    other_subject = _record("wi-other", subject="other", recorded_at="2026-05-01T00:00:00Z")
    other_type = _record("ph-1", record_type="score:phase", recorded_at="2026-05-01T00:00:00Z")
    wanted = _record("wi-1")

    found = current_work_item("task", [other_subject, other_type, wanted])

    assert found is not None
    assert found.id == "wi-1"


def test_r14_current_work_item_is_none_without_current_version() -> None:
    only = _record("wi-1", state="superseded")

    assert current_work_item("task", [only]) is None
    assert current_work_item("task", []) is None


def test_plan_fields_carry_profile_and_needs_only_when_stored() -> None:
    routed = read_work_item(_record("wi-1", payload=_valid(profile="ui", needs=["frontend"])))
    plain = read_work_item(_record("wi-2", payload=_valid()))

    assert routed.plan_fields()["profile"] == "ui"
    assert routed.plan_fields()["needs"] == ["frontend"]
    assert not {"profile", "needs"} & plain.plan_fields().keys()
