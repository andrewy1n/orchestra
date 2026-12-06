from __future__ import annotations

from collections import Counter

from orchestra.canon import record_payload
from orchestra.canon.backend import open_backend
from orchestra.canon.check_run import read_check_run, readable_records
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.score.facts.work_item_facts import record_phase
from orchestra.score.lookups import live_work_items, phase_versions, readable_acceptances
from orchestra.score.planning.acceptance import ACCEPTANCE_TYPE, read_acceptance
from orchestra.score.planning.work_item import (
    WORK_ITEM_TYPE,
    read_work_item,
    readable_work_items,
)


def _text(record: Record, key: str) -> str:
    value = record_payload(record).get(key)
    return value if isinstance(value, str) else ""


def tasks_of(records: list[Record], phase: str) -> list[Record]:
    return live_work_items(phase, records)


def belongs_to(
    record: Record, phase: str, acceptance_ids: set[str], task_subjects: set[str]
) -> bool:
    kind = record["record_type"]
    if kind == "tuner:check-run":
        return read_check_run(record).criterion_id in acceptance_ids or record[
            "subject"
        ].startswith(phase + "-")
    if kind == "conductor:execution-report":
        return _text(record, "work_item") in task_subjects
    if kind == WORK_ITEM_TYPE:
        return read_work_item(record).phase == phase
    return record_phase(record) == phase or bool(phase_versions(phase, [record]))


def count_operations(project: Project, phase: str) -> tuple[Counter[str], int]:
    records = readable_acceptances(readable_work_items(readable_records(project.records())))
    tasks = tasks_of(records, phase)
    subjects = {t["subject"] for t in tasks}
    acceptance_ids = {
        r["id"]
        for r in records
        if r["record_type"] == ACCEPTANCE_TYPE and read_acceptance(r).phase == phase
    }
    members = {
        r["id"]: r["record_type"] for r in records if belongs_to(r, phase, acceptance_ids, subjects)
    }
    counts: Counter[str] = Counter()
    for record_id, chain in open_backend(
        project.store_path, read_only=project.read_only
    ).iter_chains():
        if record_id in members:
            counts[members[record_id]] += len(chain)
    return counts, len(tasks)
