from __future__ import annotations

from collections.abc import Sequence

from orchestra.canon.check_run import CheckRun, read_check_runs
from orchestra.canon.lifecycle import OPEN_STAGED_STATES, is_inactive
from orchestra.canon.types import Record
from orchestra.score.lookups import (
    WorkItemOwners,
    record_order,
    records_by_prefix,
    work_item_owners,
)
from orchestra.score.planning.effort import record_effort
from orchestra.score.workflow.workflow_blockers import is_signed


def _belongs(record: Record, task: Record, owners: WorkItemOwners) -> bool:
    if not owners.owns(record["subject"], task):
        return False
    own = record_effort(record)
    return own is None or own == (record_effort(task) or "")


def _latest_runs(checks: Sequence[Record]) -> dict[str, CheckRun]:
    latest: dict[str, CheckRun] = {}
    for run in sorted(read_check_runs(checks), key=lambda run: record_order(run.record)):
        if is_inactive(run.record["lifecycle_state"]):
            continue
        latest[run.criterion_id] = run
    return latest


def _task_awaits(
    task: Record,
    owners: WorkItemOwners,
    acceptances: Sequence[Record],
    latest: dict[str, CheckRun],
) -> bool:
    mine = [
        record
        for record in acceptances
        if not is_inactive(record["lifecycle_state"]) and _belongs(record, task, owners)
    ]
    runs = [latest.get(record["id"]) for record in mine]
    if not mine or any(run is None or run.result != "pass" for run in runs):
        return False
    return any(run is not None and run.method == "manual" and not is_signed(run) for run in runs)


class SignoffIndex:
    def __init__(
        self,
        work_items: Sequence[Record] | WorkItemOwners,
        acceptances: Sequence[Record],
        checks: Sequence[Record],
    ) -> None:
        self._work_items = work_items
        self._acceptances = acceptances
        self._checks = checks
        self._owners: WorkItemOwners | None = None
        self._by_prefix: dict[str, list[Record]] = {}
        self._latest: dict[str, CheckRun] = {}

    def awaiting(self, phase_state: str, members: Sequence[Record]) -> bool:
        open_tasks = [task for task in members if task["lifecycle_state"] in OPEN_STAGED_STATES]
        if phase_state == "done" or not open_tasks:
            return False
        if self._owners is None:
            self._latest = _latest_runs(self._checks)
            if not self._acceptances:
                return False
            self._by_prefix = records_by_prefix(self._acceptances)
            self._owners = (
                self._work_items
                if isinstance(self._work_items, WorkItemOwners)
                else work_item_owners(self._work_items)
            )
        return all(
            _task_awaits(task, self._owners, self._by_prefix.get(task["subject"], ()), self._latest)
            for task in open_tasks
        )


def awaiting_signoff(
    phase_state: str,
    members: Sequence[Record],
    work_items: Sequence[Record],
    acceptances: Sequence[Record],
    checks: Sequence[Record],
) -> bool:
    return SignoffIndex(work_items, acceptances, checks).awaiting(phase_state, members)
