from __future__ import annotations

from collections import Counter
from collections.abc import Generator, Iterator
from contextlib import contextmanager

from orchestra.canon import record_payload
from orchestra.canon.backend import open_backend
from orchestra.canon.check_run import CHECK_RUN_TYPE, read_check_run, readable_records
from orchestra.canon.project import Project
from orchestra.canon.typed_cache import TypedRecords, use_typed_records
from orchestra.canon.types import Record
from orchestra.conductor.verification.evidence.head_evidence import (
    EvidenceIndex,
    review_check_runs,
)
from orchestra.score.facts.work_item_facts import record_phase
from orchestra.score.lookups import (
    build_prepared,
    live_work_items,
    readable_acceptances,
    use_prepared,
)
from orchestra.score.planning.acceptance import ACCEPTANCE_TYPE, read_acceptance
from orchestra.score.planning.work_item import (
    WORK_ITEM_TYPE,
    read_work_item,
    readable_work_items,
)

EXECUTION_REPORT = "conductor:execution-report"
PHASE_TYPE = "score:phase"
SPECIFICATION = "score:specification"
REPAIR_LINK = "conductor:repair-link"


def _text(record: Record, key: str) -> str:
    value = record_payload(record).get(key)
    return value if isinstance(value, str) else ""


def tasks_of(records: list[Record], phase: str) -> list[Record]:
    return live_work_items(phase, records)


def belongs_to(
    record: Record, phase: str, acceptance_ids: set[str], task_subjects: set[str]
) -> bool:
    kind = record["record_type"]
    if kind == CHECK_RUN_TYPE:
        return read_check_run(record).criterion_id in acceptance_ids or record[
            "subject"
        ].startswith(phase + "-")
    if kind == EXECUTION_REPORT:
        return _text(record, "work_item") in task_subjects
    if kind == WORK_ITEM_TYPE:
        return read_work_item(record).phase == phase
    return record_phase(record) == phase or (kind == PHASE_TYPE and record["subject"] == phase)


def _phases_before_hyphens(subject: str) -> Iterator[str]:
    for index, character in enumerate(subject):
        if character == "-":
            yield subject[:index]


class PhaseIndex:
    """The records of one snapshot grouped by phase, so that a phase reads only its own.

    Build it with `open_index`, and read it only inside that context.
    """

    def __init__(self, project: Project, records: list[Record]) -> None:
        self.records = records
        self._project = project
        self._lengths: dict[str, int] | None = None
        self._acceptances: dict[str, set[str]] = {}
        self._checks_by_criterion: dict[str, list[Record]] = {}
        self._checks_by_prefix: dict[str, list[Record]] = {}
        self._reports: dict[str, list[Record]] = {}
        self._items: dict[str, list[Record]] = {}
        self._others: dict[str, list[Record]] = {}
        self._phase_records: dict[str, list[Record]] = {}
        self._specifications: dict[str, list[Record]] = {}
        self._repairs: dict[str, list[Record]] = {}
        self._efforts: set[str] = set()
        for record in records:
            self._add(record)
        self._evidence = EvidenceIndex(records)

    def _add(self, record: Record) -> None:
        kind = record["record_type"]
        if kind == CHECK_RUN_TYPE:
            run = read_check_run(record)
            self._efforts.add(run.effort)
            self._checks_by_criterion.setdefault(run.criterion_id, []).append(record)
            for phase in _phases_before_hyphens(record["subject"]):
                self._checks_by_prefix.setdefault(phase, []).append(record)
            return
        if kind == EXECUTION_REPORT:
            self._reports.setdefault(_text(record, "work_item"), []).append(record)
            return
        if kind == WORK_ITEM_TYPE:
            phase = read_work_item(record).phase
            if phase is not None:
                self._items.setdefault(phase, []).append(record)
            return
        if kind == ACCEPTANCE_TYPE:
            phase = read_acceptance(record).phase
            if phase is not None:
                self._acceptances.setdefault(phase, set()).add(record["id"])
        recorded = record_phase(record)
        if recorded is not None:
            self._others.setdefault(recorded, []).append(record)
        if kind == PHASE_TYPE:
            self._phase_records.setdefault(record["subject"], []).append(record)
        elif kind == SPECIFICATION:
            self._specifications.setdefault(_text(record, "phase"), []).append(record)
        elif kind == REPAIR_LINK:
            self._repairs.setdefault(_text(record, "phase"), []).append(record)

    def tasks(self, phase: str) -> list[Record]:
        return tasks_of(self.records, phase)

    def members(self, phase: str) -> dict[str, Record]:
        """The records that `belongs_to` accepts for `phase`, by id."""
        subjects = {task["subject"] for task in self.tasks(phase)}
        found: dict[str, Record] = {}
        groups = [
            *(self._checks_by_criterion.get(i, ()) for i in self._acceptances.get(phase, ())),
            self._checks_by_prefix.get(phase, ()),
            *(self._reports.get(subject, ()) for subject in subjects),
            self._items.get(phase, ()),
            self._others.get(phase, ()),
            self._phase_records.get(phase, ()),
        ]
        for group in groups:
            for record in group:
                found[record["id"]] = record
        return found

    def specifications(self, phase: str) -> list[Record]:
        return self._specifications.get(phase, [])

    def repairs(self, phase: str) -> list[Record]:
        return self._repairs.get(phase, [])

    def phase_records(self, phase: str) -> list[Record]:
        """The records of other types whose phase is `phase`."""
        return self._others.get(phase, [])

    def review_rounds(self, phase: str) -> int:
        return sum(
            len(review_check_runs(self._evidence, phase, effort))
            for effort in sorted(self._efforts)
        )

    def operations(self, members: dict[str, Record]) -> Counter[str]:
        if self._lengths is None:
            backend = open_backend(self._project.store_path, read_only=self._project.read_only)
            self._lengths = {record_id: len(chain) for record_id, chain in backend.iter_chains()}
        counts: Counter[str] = Counter()
        for record_id in sorted(members):
            length = self._lengths.get(record_id)
            if length is not None:
                counts[members[record_id]["record_type"]] += length
        return counts


@contextmanager
def open_index(project: Project) -> Generator[PhaseIndex, None, None]:
    typed = TypedRecords()
    with use_typed_records(typed):
        records = readable_acceptances(readable_work_items(readable_records(project.records())))
        with use_prepared(build_prepared(records, typed)):
            yield PhaseIndex(project, records)


def count_operations(project: Project, phase: str) -> tuple[Counter[str], int]:
    with open_index(project) as index:
        return index.operations(index.members(phase)), len(index.tasks(phase))
