from __future__ import annotations

import contextvars
from collections.abc import Callable, Generator, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from threading import RLock
from typing import TypeVar

from orchestra.canon import record_payload
from orchestra.canon.check_run import CHECK_RUN_TYPE, read_check_run
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.fields import corrected_targets
from orchestra.canon.lifecycle import LIVE_STAGED_STATES, is_superseded
from orchestra.canon.payload_view import payload_field_equals, payload_items
from orchestra.canon.typed_cache import TypedRecords, use_typed_records
from orchestra.canon.types import Record
from orchestra.score.planning.acceptance import ACCEPTANCE_TYPE, Acceptance, read_acceptance
from orchestra.score.planning.work_item import WORK_ITEM_TYPE, WorkItem, read_work_item
from orchestra.tools.errors import OrchestraError


def record_order(record: Record) -> tuple[str, int, str]:
    return (
        record.get("recorded_at") or "",
        record.get("derived", {}).get("write_order", 0),
        record["id"],
    )


def latest_record(records: Iterable[Record]) -> Record | None:
    return max(records, key=record_order, default=None)


INDEXED_FIELDS = ("phase", "work_item", "assignment")


class PreparedRecordsError(OrchestraError, ValueError):
    """A prepared-record read was given a different record sequence."""


@dataclass
class PreparedRecords:
    source: Sequence[Record]
    typed: TypedRecords
    source_ids: tuple[str, ...]
    corrected: set[str]
    phases: dict[str, Record]
    by_type: dict[str, list[Record]]
    by_field: dict[tuple[str, str], dict[str, list[Record]]]
    by_id: dict[str, Record]
    positions: dict[str, int]
    by_subject: dict[tuple[str, str], list[Record]]
    owners: WorkItemOwners | None = None
    task_phases_by_effort: dict[str, dict[str | None, list[Record]]] = field(
        default_factory=dict[str, dict[str | None, list[Record]]]
    )
    owners_by_effort: dict[str, WorkItemOwners] = field(default_factory=dict)
    checks_by_effort_prefix: dict[str, dict[str, list[Record]]] = field(
        default_factory=dict[str, dict[str, list[Record]]]
    )
    lists: dict[str, list[Record]] = field(default_factory=dict[str, list[Record]])
    work_items: dict[str | None, list[Record]] | None = None
    acceptances: dict[str | None, list[Acceptance]] | None = None
    objects: dict[str, object] = field(default_factory=dict[str, object])
    lock: RLock = field(default_factory=RLock)


_prepared: contextvars.ContextVar[PreparedRecords | None] = contextvars.ContextVar(
    "prepared_records", default=None
)


_catalog: contextvars.ContextVar[PreparedRecords | None] = contextvars.ContextVar(
    "prepared_catalog", default=None
)


@contextmanager
def use_catalog(prepared: PreparedRecords) -> Generator[None, None, None]:
    token = _catalog.set(prepared)
    try:
        with use_typed_records(prepared.typed):
            yield
    finally:
        _catalog.reset(token)


def _active() -> PreparedRecords | None:
    return _prepared.get()


def build_prepared(records: Sequence[Record], typed: TypedRecords) -> PreparedRecords:
    corrected = _corrected_ids(records)
    by_type: dict[str, list[Record]] = {}
    by_field: dict[tuple[str, str], dict[str, list[Record]]] = {}
    by_subject: dict[tuple[str, str], list[Record]] = {}
    by_id: dict[str, Record] = {}
    source_ids: list[str] = []
    for record in records:
        record_type = record["record_type"]
        record_id = record["id"]
        by_id[record_id] = record
        source_ids.append(record_id)
        by_type.setdefault(record_type, []).append(record)
        by_subject.setdefault((record_type, record["subject"]), []).append(record)
        for name, value in payload_items(record):
            if name in INDEXED_FIELDS and isinstance(value, str):
                by_field.setdefault((record_type, name), {}).setdefault(value, []).append(record)
    return PreparedRecords(
        records,
        typed,
        tuple(source_ids),
        corrected,
        _phases_from(by_type.get("score:phase", ()), corrected),
        by_type,
        by_field,
        by_id,
        {record_id: index for index, record_id in enumerate(source_ids)},
        by_subject,
    )


def finish_prepared(prepared: PreparedRecords) -> None:
    with use_prepared(prepared):
        prepared.work_items = _work_items_by_phase(prepared.source)
        prepared.acceptances = _acceptances_by_phase(prepared.source)
        work_items = prepared.by_type.get(WORK_ITEM_TYPE, [])
        prepared.owners = WorkItemOwners(work_items)
        tasks_by_effort: dict[str, list[Record]] = {}
        for record in work_items:
            item = read_work_item(record)
            tasks_by_effort.setdefault(item.effort, []).append(record)
            phases = prepared.task_phases_by_effort.setdefault(item.effort, {})
            phases.setdefault(item.phase, []).append(record)
        prepared.owners_by_effort.update(
            (effort, WorkItemOwners(tasks)) for effort, tasks in tasks_by_effort.items()
        )
        checks_by_effort: dict[str, list[Record]] = {}
        for record in prepared.by_type.get(CHECK_RUN_TYPE, ()):
            checks_by_effort.setdefault(read_check_run(record).effort, []).append(record)
        prepared.checks_by_effort_prefix.update(
            (effort, records_by_prefix(checks)) for effort, checks in checks_by_effort.items()
        )


@contextmanager
def use_prepared(prepared: PreparedRecords) -> Generator[None, None, None]:
    token = _prepared.set(prepared)
    try:
        with use_typed_records(prepared.typed):
            yield
    finally:
        _prepared.reset(token)


@contextmanager
def prepare_records(records: Sequence[Record]) -> Generator[None, None, None]:
    active = _active()
    if active is not None and records is active.source:
        yield
        return
    catalog = _catalog.get()
    if catalog is not None and records is catalog.source:
        with use_prepared(catalog):
            yield
        return
    typed = catalog.typed if catalog is not None else TypedRecords()
    with use_prepared(build_prepared(records, typed)):
        yield


def _same_ids(prepared: PreparedRecords, records: Sequence[Record]) -> bool:
    if records is prepared.source:
        return True
    ids = prepared.source_ids
    return len(records) == len(ids) and all(
        record["id"] == expected for record, expected in zip(records, ids, strict=True)
    )


def same_prepared_source(records: Sequence[Record]) -> bool:
    """Whether ``records`` is the active prepared sequence, in the same order."""
    prepared = _active()
    if prepared is not None:
        return _same_ids(prepared, records)
    catalog = _catalog.get()
    return catalog is not None and records is catalog.source


def _prepared_for(records: Sequence[Record]) -> PreparedRecords | None:
    prepared = _active()
    if prepared is None:
        catalog = _catalog.get()
        return catalog if catalog is not None and records is catalog.source else None
    if _same_ids(prepared, records):
        return prepared
    raise PreparedRecordsError(
        "prepared record cache does not match the records passed to this read"
    )


def records_of_type(records: Sequence[Record], record_type: str) -> Sequence[Record]:
    prepared = _prepared_for(records)
    if prepared is not None:
        return prepared.by_type.get(record_type, ())
    return [record for record in records if record["record_type"] == record_type]


def records_by_field(
    records: Sequence[Record], record_type: str, field: str, value: str
) -> Sequence[Record]:
    if field not in INDEXED_FIELDS:
        raise PreparedRecordsError(f"records are not indexed by {field!r}")
    prepared = _prepared_for(records)
    if prepared is not None:
        return prepared.by_field.get((record_type, field), {}).get(value, ())
    return [
        record
        for record in records_of_type(records, record_type)
        if payload_field_equals(record, field, value)
    ]


def records_by_subject(
    records: Sequence[Record], record_type: str, subject: str
) -> Sequence[Record]:
    prepared = _prepared_for(records)
    if prepared is not None:
        return prepared.by_subject.get((record_type, subject), ())
    return [
        record for record in records_of_type(records, record_type) if record["subject"] == subject
    ]


def records_by_id(records: Sequence[Record]) -> Mapping[str, Record]:
    prepared = _prepared_for(records)
    if prepared is not None:
        return prepared.by_id
    return {record["id"]: record for record in records}


def cached_object(records: Sequence[Record], key: str, build: Callable[[], object]) -> object:
    prepared = _prepared_for(records)
    if prepared is None:
        return build()
    with prepared.lock:
        found = prepared.objects.get(key)
        if found is None:
            found = build()
            prepared.objects[key] = found
        return found


def cached_records(
    records: Sequence[Record], key: str, build: Callable[[], list[Record]]
) -> list[Record]:
    prepared = _prepared_for(records)
    if prepared is None:
        return build()
    with prepared.lock:
        found = prepared.lists.get(key)
        if found is None:
            found = build()
            prepared.lists[key] = found
        return found


def phase_versions(slug: str, records: Sequence[Record]) -> list[Record]:
    return [record for record in records_by_subject(records, "score:phase", slug)]


def current_version(record_type: str, subject: str, records: Sequence[Record]) -> Record | None:
    corrected = corrected_ids(records)
    return latest_record(
        record
        for record in records_by_subject(records, record_type, subject)
        if not is_superseded(record["lifecycle_state"]) and record["id"] not in corrected
    )


def current_work_item(subject: str, records: Sequence[Record]) -> WorkItem | None:
    found = current_version(WORK_ITEM_TYPE, subject, records)
    return None if found is None else read_work_item(found)


def current_phase(slug: str, records: Sequence[Record]) -> Record | None:
    prepared = _prepared_for(records)
    if prepared is not None:
        return prepared.phases.get(slug)
    return current_version("score:phase", slug, records)


def _phases_from(records: Sequence[Record], corrected: set[str]) -> dict[str, Record]:
    order: dict[str, None] = {}
    best: dict[str, Record] = {}
    for record in records:
        if record["record_type"] != "score:phase":
            continue
        subject = record["subject"]
        order.setdefault(subject, None)
        if is_superseded(record["lifecycle_state"]) or record["id"] in corrected:
            continue
        current = best.get(subject)
        if current is None or (record.get("recorded_at") or "", record["id"]) > (
            current.get("recorded_at") or "",
            current["id"],
        ):
            best[subject] = record
    return {subject: best[subject] for subject in order if subject in best}


def current_phases(records: Sequence[Record]) -> dict[str, Record]:
    prepared = _prepared_for(records)
    if prepared is not None:
        return prepared.phases
    return _phases_from(records, _corrected_ids(records))


def _work_items_by_phase(records: Sequence[Record]) -> dict[str | None, list[Record]]:
    grouped: dict[str | None, list[Record]] = {}
    for record in records_of_type(records, WORK_ITEM_TYPE):
        if record["lifecycle_state"] in LIVE_STAGED_STATES:
            grouped.setdefault(read_work_item(record).phase, []).append(record)
    return grouped


def live_work_items(slug: str | None, records: Sequence[Record]) -> list[Record]:
    phase = slug or None
    prepared = _prepared_for(records)
    if prepared is None:
        return _work_items_by_phase(records).get(phase, [])
    if prepared.work_items is None:
        prepared.work_items = _work_items_by_phase(records)
    return list(prepared.work_items.get(phase, ()))


def dependencies(item: Record) -> list[str]:
    if item["record_type"] == WORK_ITEM_TYPE:
        return list(read_work_item(item).depends_on)
    value = record_payload(item).get("depends_on")
    if not isinstance(value, list):
        return []
    return [entry for entry in value if isinstance(entry, str)]


def closing_work_items(slug: str | None, records: Sequence[Record]) -> list[Record]:
    items = live_work_items(slug, records)
    if len(items) < 2:
        return []
    closing: list[Record] = []
    for item in items:
        named = set(dependencies(item))
        others = [other for other in items if other["id"] != item["id"]]
        if all(other["subject"] in named or other["id"] in named for other in others):
            closing.append(item)
    return closing


def closing_work_item(slug: str | None, records: Sequence[Record]) -> Record | None:
    return latest_record(closing_work_items(slug, records))


def subject_prefixes(subject: str) -> Iterator[str]:
    yield subject
    for index in range(len(subject) - 1, -1, -1):
        if subject[index] == "-":
            yield subject[:index]


_Group = TypeVar("_Group")
_Candidate = TypeVar("_Candidate")


def subject_owners(
    subject: str,
    candidates: Callable[[str], Iterable[tuple[_Group, int, _Candidate]]],
) -> dict[_Group, _Candidate]:
    """Pick an owner per group from candidates indexed by exact subject."""
    best: dict[_Group, tuple[tuple[int, int], _Candidate]] = {}
    for depth, prefix in enumerate(subject_prefixes(subject)):
        for group, index, candidate in candidates(prefix):
            rank = (depth, index)
            current = best.get(group)
            if current is None or rank < current[0]:
                best[group] = (rank, candidate)
    return {group: candidate for group, (_, candidate) in best.items()}


def owning_work_item(subject: str, work_items: Sequence[Record]) -> Record | None:
    indexed: dict[str, tuple[None, int, Record]] = {}
    for index, item in enumerate(work_items):
        indexed.setdefault(item["subject"], (None, index, item))

    def candidates(prefix: str) -> Iterator[tuple[None, int, Record]]:
        if (candidate := indexed.get(prefix)) is not None:
            yield candidate

    return subject_owners(subject, candidates).get(None)


def records_by_prefix(records: Sequence[Record]) -> dict[str, list[Record]]:
    grouped: dict[str, list[Record]] = {}
    for record in records:
        for prefix in subject_prefixes(record["subject"]):
            grouped.setdefault(prefix, []).append(record)
    return grouped


class WorkItemOwners:
    def __init__(self, items: Sequence[Record]) -> None:
        self.live: dict[tuple[str | None, str], tuple[int, Record]] = {}
        self.positions: dict[str, int] = {}
        for position, item in enumerate(items):
            self.positions.setdefault(item["id"], position)
            if item["lifecycle_state"] in LIVE_STAGED_STATES:
                key = (read_work_item(item).phase, item["subject"])
                self.live.setdefault(key, (position, item))

    def owns(self, subject: str, task: Record) -> bool:
        phase = read_work_item(task).phase
        position = self.positions.get(task["id"])

        def candidates(prefix: str) -> Iterator[tuple[None, int, Record]]:
            if prefix == task["subject"] and position is not None:
                yield None, position, task
            if (live := self.live.get((phase, prefix))) is not None:
                yield None, *live

        owner = subject_owners(subject, candidates).get(None)
        return owner is not None and owner["id"] == task["id"]


def work_item_owners(items: Sequence[Record]) -> WorkItemOwners:
    prepared = _active()
    if prepared is not None and items is prepared.by_type.get(WORK_ITEM_TYPE):
        if prepared.owners is None:
            prepared.owners = WorkItemOwners(items)
        return prepared.owners
    return WorkItemOwners(items)


def _readable_acceptances(records: Iterable[Record]) -> Iterator[tuple[Record, Acceptance | None]]:
    stored = list(records)
    corrected = _corrected_ids(r for r in stored if r["record_type"] == ACCEPTANCE_TYPE)
    for record in stored:
        if record["record_type"] != ACCEPTANCE_TYPE:
            yield record, None
            continue
        try:
            acceptance = read_acceptance(record)
        except RecordShapeError:
            if not is_superseded(record["lifecycle_state"]) and record["id"] not in corrected:
                raise
            continue
        yield record, acceptance


def readable_acceptances(records: Iterable[Record]) -> list[Record]:
    """`records` without bad superseded or corrected acceptances; any other bad one raises."""
    return [record for record, _ in _readable_acceptances(records)]


def active_acceptances(records: Iterable[Record]) -> list[Acceptance]:
    return [
        acceptance
        for record, acceptance in _readable_acceptances(records)
        if acceptance is not None and record["lifecycle_state"] == "active"
    ]


def _acceptances_by_phase(records: Sequence[Record]) -> dict[str | None, list[Acceptance]]:
    grouped: dict[str | None, list[Acceptance]] = {}
    for acceptance in active_acceptances(records_of_type(records, ACCEPTANCE_TYPE)):
        grouped.setdefault(acceptance.phase, []).append(acceptance)
    return grouped


def live_acceptances(slug: str | None, records: Sequence[Record]) -> list[Acceptance]:
    prepared = _prepared_for(records)
    if prepared is None:
        return _acceptances_by_phase(records).get(slug, [])
    if prepared.acceptances is None:
        prepared.acceptances = _acceptances_by_phase(records)
    return list(prepared.acceptances.get(slug, ()))


def acceptances_of(
    slug: str | None,
    item: Record,
    work_items: Sequence[Record],
    acceptances: Sequence[Record],
) -> list[Record]:
    phase_items = live_work_items(slug, work_items)
    owned: list[Record] = []
    for acceptance in live_acceptances(slug, acceptances):
        owner = owning_work_item(acceptance.subject, phase_items)
        if owner is not None and owner["id"] == item["id"]:
            owned.append(acceptance.record)
    return owned


def _corrected_ids(records: Iterable[Record]) -> set[str]:
    corrected: set[str] = set()
    for record in records:
        corrected.update(corrected_targets(record))
        derived = record.get("derived")
        if isinstance(derived, dict) and derived.get("corrected"):
            corrected.add(record["id"])
    return corrected


def corrected_ids(records: Iterable[Record], *, snapshot: bool = True) -> set[str]:
    """Return the ids that a correction names or that carry ``derived.corrected``.

    Pass ``snapshot=True`` only when ``records`` is the exact sequence that the active prepared
    snapshot was built from. The read then reuses the snapshot. Pass ``snapshot=False`` for any
    other records, such as a fresh read or a subset. The read then scans ``records`` only.
    """
    if not snapshot:
        return _corrected_ids(records)
    if _active() is None and _catalog.get() is None:
        return _corrected_ids(records)
    if not isinstance(records, Sequence):
        if _active() is None:
            return _corrected_ids(records)
        raise PreparedRecordsError(
            "prepared record cache does not match the records passed to this read"
        )
    prepared = _prepared_for(records)
    if prepared is None:
        return _corrected_ids(records)
    return prepared.corrected


def check_run_criteria(acceptance: Record) -> tuple[str, ...]:
    return tuple(dict.fromkeys((acceptance["id"], acceptance["subject"])))
