from __future__ import annotations

from collections.abc import Sequence

from orchestra.canon import record_payload
from orchestra.canon.lifecycle import is_inactive
from orchestra.canon.types import Record
from orchestra.score.planning.acceptance import ACCEPTANCE_TYPE, read_acceptance
from orchestra.score.planning.work_item import WORK_ITEM_TYPE, read_work_item


def records_for_phase(records: Sequence[Record], phase: str, effort: str) -> list[Record]:
    matched: list[Record] = []
    for record in records:
        if is_inactive(record["lifecycle_state"]):
            continue
        if record["record_type"] == WORK_ITEM_TYPE:
            item = read_work_item(record)
            record_effort, record_phase = item.effort, item.phase
        elif record["record_type"] == ACCEPTANCE_TYPE:
            acceptance = read_acceptance(record)
            record_effort, record_phase = acceptance.effort, acceptance.phase
        else:
            payload = record_payload(record)
            record_effort, record_phase = payload.get("effort"), payload.get("phase")
        if record_effort and record_effort != effort:
            continue
        if record_phase == phase:
            matched.append(record)
    return matched


def spec_weight(record: Record) -> str:
    weight = record_payload(record).get("weight")
    return weight if isinstance(weight, str) else ""


def design_decisions(record: Record) -> tuple[str, ...]:
    decisions = record_payload(record).get("decisions")
    if not isinstance(decisions, list):
        return ()
    return tuple(item for item in decisions if isinstance(item, str))


def spec_requirements(record: Record) -> tuple[str, ...]:
    requirements = record_payload(record).get("requirements")
    if not isinstance(requirements, list):
        return ()
    return tuple(item for item in requirements if isinstance(item, str))
