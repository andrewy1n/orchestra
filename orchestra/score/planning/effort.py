from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from orchestra.canon import record_payload
from orchestra.canon.check_run import CHECK_RUN_TYPE, check_run_effort
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.fields import optional_text, required_text
from orchestra.canon.lifecycle import is_inactive
from orchestra.canon.types import Record
from orchestra.score.lookups import latest_record
from orchestra.score.planning.acceptance import ACCEPTANCE_TYPE, read_acceptance
from orchestra.score.planning.work_item import WORK_ITEM_TYPE, read_work_item

EFFORT = "score:effort"


@dataclass(frozen=True)
class Effort:
    id: str
    subject: str
    goal: str
    kind: str
    status: Literal["open", "closed"] | None
    autonomy: Literal["gated", "auto-plan", "auto-phases"] | None
    record: Record


@dataclass(frozen=True)
class EffortScanFinding:
    record_id: str
    record_type: str
    field: str
    message: str


def read_effort(record: Record) -> Effort:
    payload = record_payload(record)
    goal = required_text(record, payload, "goal")
    kind = required_text(record, payload, "kind")
    status = optional_text(record, payload, "status")
    autonomy = optional_text(record, payload, "autonomy")
    if status is not None and status != "open" and status != "closed":
        raise RecordShapeError(record["id"], "status", "must be open or closed")
    if (
        autonomy is not None
        and autonomy != "gated"
        and autonomy != "auto-plan"
        and autonomy != "auto-phases"
    ):
        raise RecordShapeError(record["id"], "autonomy", "must be gated, auto-plan or auto-phases")
    return Effort(
        id=record["id"],
        subject=record["subject"],
        goal=goal,
        kind=kind,
        status=status,
        autonomy=autonomy,
        record=record,
    )


def record_effort(record: Record) -> str | None:
    if record["record_type"] == WORK_ITEM_TYPE:
        return read_work_item(record).effort
    if record["record_type"] == ACCEPTANCE_TYPE:
        return read_acceptance(record).effort
    if record["record_type"] == CHECK_RUN_TYPE:
        return check_run_effort(record)
    effort = record_payload(record).get("effort")
    return effort if isinstance(effort, str) else None


def _live_efforts(records: Sequence[Record]) -> list[Record]:
    return [
        record
        for record in records
        if record["record_type"] == EFFORT and not is_inactive(record["lifecycle_state"])
    ]


def current_effort(records: Sequence[Record], subject: str) -> Effort | None:
    record = latest_record(r for r in _live_efforts(records) if r["subject"] == subject)
    return read_effort(record) if record is not None else None


def current_efforts(records: Sequence[Record]) -> dict[str, Effort]:
    grouped: dict[str, list[Record]] = {}
    for record in _live_efforts(records):
        grouped.setdefault(record["subject"], []).append(record)
    result: dict[str, Effort] = {}
    for subject in sorted(grouped):
        latest = latest_record(grouped[subject])
        if latest is not None:
            result[subject] = read_effort(latest)
    return result


def scan_effort_records(records: Sequence[Record]) -> list[EffortScanFinding]:
    findings: list[EffortScanFinding] = []
    for record in _live_efforts(records):
        try:
            read_effort(record)
        except RecordShapeError as error:
            findings.append(
                EffortScanFinding(
                    error.record_id, record["record_type"], error.field, error.message
                )
            )
    return findings
