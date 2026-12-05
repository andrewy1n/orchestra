from __future__ import annotations

import contextvars
from collections.abc import Callable, Generator, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field

from orchestra.canon import record_payload
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.types import Record
from orchestra.score.planning.acceptance import ACCEPTANCE_TYPE, Acceptance, read_acceptance
from orchestra.score.planning.work_item import WORK_ITEM_TYPE, WorkItem, read_work_item

LIVE_WORK_ITEM_STATES = ("planned", "in_progress", "done")


def record_order(record: Record) -> tuple[str, int, str]:
    return (
        record.get("recorded_at") or "",
        record.get("derived", {}).get("write_order", 0),
        record["id"],
    )


def latest_record(records: Iterable[Record]) -> Record | None:
    return max(records, key=record_order, default=None)


class PreparedRecordsError(ValueError):
    """A prepared-record read was given a different record sequence."""


@dataclass
class _Prepared:
    source_ids: tuple[str, ...]
    corrected: set[str]
    phases: dict[str, Record]
    by_type: dict[str, list[Record]]
    lists: dict[str, list[Record]] = field(default_factory=dict[str, list[Record]])
    work_items: dict[str | None, list[Record]] | None = None
    acceptances: dict[str, list[Acceptance]] | None = None
    objects: dict[str, object] = field(default_factory=dict[str, object])


_prepared: contextvars.ContextVar[_Prepared | None] = contextvars.ContextVar(
    "prepared_records", default=None
)


def _active() -> _Prepared | None:
    return _prepared.get()


@contextmanager
def prepare_records(records: Sequence[Record]) -> Generator[None, None, None]:
    """Reuse one corrected-id set and type index for repeated reads of ``records``."""
    corrected = _corrected_ids(records)
    by_type: dict[str, list[Record]] = {}
    for record in records:
        by_type.setdefault(record["record_type"], []).append(record)
    token = _prepared.set(
        _Prepared(
            tuple(record["id"] for record in records),
            corrected,
            _phases_from(records, corrected),
            by_type,
        )
    )
    try:
        yield
    finally:
        _prepared.reset(token)


def _same_ids(prepared: _Prepared, records: Sequence[Record]) -> bool:
    ids = prepared.source_ids
    return len(records) == len(ids) and all(
        record["id"] == expected for record, expected in zip(records, ids, strict=True)
    )


def same_prepared_source(records: Sequence[Record]) -> bool:
    """Whether ``records`` is the active prepared sequence, in the same order."""
    prepared = _active()
    return prepared is not None and _same_ids(prepared, records)


def _prepared_for(records: Sequence[Record]) -> _Prepared | None:
    prepared = _active()
    if prepared is None:
        return None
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


def cached_object(records: Sequence[Record], key: str, build: Callable[[], object]) -> object:
    prepared = _prepared_for(records)
    if prepared is None:
        return build()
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
    found = prepared.lists.get(key)
    if found is None:
        found = build()
        prepared.lists[key] = found
    return found


def phase_versions(slug: str, records: Sequence[Record]) -> list[Record]:
    return [
        record
        for record in records
        if record["record_type"] == "score:phase" and record["subject"] == slug
    ]


def current_version(record_type: str, subject: str, records: Sequence[Record]) -> Record | None:
    corrected = corrected_ids(records)
    return latest_record(
        record
        for record in records
        if record["record_type"] == record_type
        and record["subject"] == subject
        and record["lifecycle_state"] != "superseded"
        and record["id"] not in corrected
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
        if record["lifecycle_state"] == "superseded" or record["id"] in corrected:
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
        if record["lifecycle_state"] in LIVE_WORK_ITEM_STATES:
            grouped.setdefault(read_work_item(record).phase, []).append(record)
    return grouped


def live_work_items(slug: str, records: Sequence[Record]) -> list[Record]:
    prepared = _prepared_for(records)
    if prepared is None:
        return _work_items_by_phase(records).get(slug, [])
    if prepared.work_items is None:
        prepared.work_items = _work_items_by_phase(records)
    return list(prepared.work_items.get(slug, ()))


def dependencies(item: Record) -> list[str]:
    if item["record_type"] == WORK_ITEM_TYPE:
        return list(read_work_item(item).depends_on)
    value = record_payload(item).get("depends_on")
    if not isinstance(value, list):
        return []
    return [entry for entry in value if isinstance(entry, str)]


def closing_work_items(slug: str, records: Sequence[Record]) -> list[Record]:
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


def closing_work_item(slug: str, records: Sequence[Record]) -> Record | None:
    return latest_record(closing_work_items(slug, records))


def _matches(subject: str, item: Record) -> bool:
    name = item["subject"]
    return subject == name or subject.startswith(f"{name}-")


def owning_work_item(subject: str, work_items: Sequence[Record]) -> Record | None:
    matching = [item for item in work_items if _matches(subject, item)]
    return max(matching, key=lambda item: len(item["subject"]), default=None)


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
            if record["lifecycle_state"] != "superseded" and record["id"] not in corrected:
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


def _acceptances_by_phase(records: Sequence[Record]) -> dict[str, list[Acceptance]]:
    grouped: dict[str, list[Acceptance]] = {}
    for acceptance in active_acceptances(records):
        grouped.setdefault(acceptance.phase or "", []).append(acceptance)
    return grouped


def live_acceptances(slug: str, records: Sequence[Record]) -> list[Acceptance]:
    prepared = _prepared_for(records)
    if prepared is None:
        return _acceptances_by_phase(records).get(slug, [])
    if prepared.acceptances is None:
        prepared.acceptances = _acceptances_by_phase(records)
    return list(prepared.acceptances.get(slug, ()))


def acceptances_of(
    slug: str,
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


def direct_corrected_ids(records: Iterable[Record]) -> set[str]:
    """Corrected ids named or marked by ``records``, ignoring a prepared cache."""
    return _corrected_ids(records)


def _corrected_ids(records: Iterable[Record]) -> set[str]:
    corrected: set[str] = set()
    for record in records:
        corrected.update((record.get("relationships") or {}).get("corrects") or [])
        if record.get("derived", {}).get("corrected"):
            corrected.add(record["id"])
    return corrected


def corrected_ids(records: Iterable[Record]) -> set[str]:
    if _active() is None:
        return _corrected_ids(records)
    if not isinstance(records, Sequence):
        raise PreparedRecordsError(
            "prepared record cache does not match the records passed to this read"
        )
    prepared = _prepared_for(records)
    if prepared is None:
        return _corrected_ids(records)
    return prepared.corrected


def check_run_criteria(acceptance: Record) -> tuple[str, ...]:
    return tuple(dict.fromkeys((acceptance["id"], acceptance["subject"])))
