from __future__ import annotations

from dataclasses import dataclass

from orchestra.canon.types import Record
from orchestra.score.planning.work_item import read_work_item


@dataclass(frozen=True)
class RedispatchFacts:
    task: str
    revision: str
    attempts: int
    dispatch_id: str | None
    dispatch_started_at: str | None
    assignee: str
    write_root: str | None


def redispatch_facts(record: Record) -> RedispatchFacts:
    item = read_work_item(record)
    return RedispatchFacts(
        task=item.subject,
        revision=record["revision"],
        attempts=item.attempts,
        dispatch_id=item.dispatch_id,
        dispatch_started_at=item.dispatch_started_at,
        assignee=item.assignee,
        write_root=item.write_root or None,
    )
