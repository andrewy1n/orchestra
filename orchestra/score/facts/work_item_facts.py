from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace

from orchestra.canon import record_payload
from orchestra.canon.check_run import CHECK_RUN_TYPE, check_run_effort
from orchestra.canon.lifecycle import LIVE_STAGED_STATES
from orchestra.canon.types import JsonValue, Record, get_string
from orchestra.score.lookups import owning_work_item
from orchestra.score.planning.acceptance import (
    ACCEPTANCE_TYPE,
    acceptance_phase,
    read_acceptance,
)
from orchestra.score.planning.executor import ExecutorTask
from orchestra.score.planning.work_item import WORK_ITEM_TYPE, read_work_item, work_item_phase


@dataclass(frozen=True)
class RecordScope:
    effort: str | None
    phase: str | None


@dataclass(frozen=True)
class WorkItemFacts:
    scope: RecordScope
    requirements: tuple[str, ...]
    decisions: tuple[str, ...]
    assignee: str | None
    write_root: str | None


def record_scope(record: Record) -> RecordScope:
    if record["record_type"] == WORK_ITEM_TYPE:
        item = read_work_item(record)
        return RecordScope(effort=item.effort, phase=item.phase)
    if record["record_type"] == ACCEPTANCE_TYPE:
        acceptance = read_acceptance(record)
        return RecordScope(effort=acceptance.effort, phase=acceptance.phase)
    if record["record_type"] == CHECK_RUN_TYPE:
        return RecordScope(effort=check_run_effort(record), phase=None)
    return RecordScope(
        effort=get_string(record_payload(record), "effort"), phase=record_phase(record)
    )


def record_phase(record: Record) -> str | None:
    """The phase of any record, without a read of the other fields of an owned record type."""
    if record["record_type"] == WORK_ITEM_TYPE:
        return work_item_phase(record)
    if record["record_type"] == ACCEPTANCE_TYPE:
        return acceptance_phase(record)
    if record["record_type"] == CHECK_RUN_TYPE:
        return None
    return get_string(record_payload(record), "phase")


def work_item_facts(record: Record) -> WorkItemFacts:
    item = read_work_item(record)
    return WorkItemFacts(
        scope=RecordScope(effort=item.effort, phase=item.phase),
        requirements=item.requirements,
        decisions=item.decisions,
        assignee=item.assignee or None,
        write_root=item.write_root or None,
    )


def executor_task(record: Record) -> ExecutorTask:
    task = written_executor_task(record)
    return replace(task, size=task.size or None)


def written_executor_task(record: Record) -> ExecutorTask:
    """The dispatch view, which keeps a blank size so the wave policy rejects it."""
    item = read_work_item(record)
    return ExecutorTask(
        subject=item.subject,
        size=item.size,
        estimate_minutes=item.estimate_minutes,
        executor=item.executor,
        assignee=item.assignee,
    )


@dataclass(frozen=True)
class TaskPlan:
    title: str
    phase: str
    size: str
    estimate_minutes: int | None
    attempts: int
    profile: str = ""
    needs: tuple[str, ...] = ()
    touches: tuple[str, ...] = ()


def task_plan(record: Record) -> TaskPlan:
    item = read_work_item(record)
    return TaskPlan(
        title=item.title,
        phase=item.phase or "",
        size=item.size or "",
        estimate_minutes=item.estimate_minutes,
        attempts=item.attempts,
        profile=item.profile or "",
        needs=item.needs,
        touches=item.touches,
    )


def work_item_status(record: Record) -> str | None:
    state = record["lifecycle_state"]
    if state == "planned":
        return "ready" if (record.get("derived") or {}).get("ready") else "waiting"
    return {"in_progress": "running", "done": "done", "withdrawn": "withdrawn"}.get(state)


def decision_choice(record: Record) -> JsonValue | None:
    return record_payload(record).get("choice")


def tasks_by_requirement(tasks: Sequence[Record], phase: str) -> dict[str, list[Record]]:
    grouped: dict[str, list[Record]] = {}
    for task in tasks:
        if task["lifecycle_state"] == "superseded":
            continue
        facts = work_item_facts(task)
        if facts.scope.phase != phase:
            continue
        for requirement in dict.fromkeys(facts.requirements):
            grouped.setdefault(requirement, []).append(task)
    return grouped


def owning_task_id(subject: str, tasks: Sequence[Record]) -> str:
    live = [task for task in tasks if task["lifecycle_state"] in LIVE_STAGED_STATES]
    owner = owning_work_item(subject, live)
    return owner["id"] if owner else ""
