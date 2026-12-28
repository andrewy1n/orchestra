"""Validation over the owners affected by a tracked record mutation."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass

from orchestra.canon import record_payload
from orchestra.canon.backend import Backend
from orchestra.canon.index import SUPERSEDED, resolve_candidates
from orchestra.canon.query import RecordQuery
from orchestra.canon.revision import memoize_stored_revisions
from orchestra.canon.schema import SchemaSet, ref_targets
from orchestra.canon.types import JsonObject, JsonValue, Record, StoredOp
from orchestra.canon.validation import (
    SubjectKey,
    ValidationErrors,
    correct_count_error,
    correct_edge_error,
    current_errors,
    record_errors,
    supersede_count_error,
    supersede_edge_error,
    validate_append_only_history,
)

Rows = dict[str, Record]


@dataclass(frozen=True)
class ValidationChanges:
    token: str
    errors: ValidationErrors
    schemas: str = ""
    history: int = 0


class SqlIndex:
    """Answer index lookups with targeted queries. With `strict`, an unreadable row raises."""

    def __init__(self, store: Backend, *, strict: bool = False) -> None:
        self.store = store
        self.strict = strict
        self.read_errors: dict[str, list[str]] = {}
        self._records: Rows = {}
        self._missing: set[str] = set()
        self._groups: dict[SubjectKey, Rows] = {}
        self._incoming: dict[str, Counter[str]] = {}
        self._sources: dict[tuple[str, ...], Rows] = {}

    def select(self, query: RecordQuery) -> Rows:
        faults: dict[str, list[str]] = {}
        rows = {
            record_id: record
            for record_id, record, _ in self.store.select_records(
                query, errors=None if self.strict else faults
            )
        }
        self.read_errors.update(faults)
        self._records.update(rows)
        return rows

    def ids(self, record_ids: set[str]) -> Rows:
        unread = record_ids - self._records.keys() - self._missing
        if unread:
            self._missing.update(
                unread - self.select(RecordQuery(record_ids=tuple(sorted(unread)))).keys()
            )
        return {key: self._records[key] for key in sorted(record_ids & self._records.keys())}

    def get_record(self, record_id: JsonValue) -> Record | None:
        if not isinstance(record_id, str):
            return None
        return self.ids({record_id}).get(record_id)

    def siblings(self, record_type: str, subject: str) -> Rows:
        key = (record_type, subject)
        if key not in self._groups:
            self._groups[key] = self.select(
                RecordQuery(record_types=(record_type,), subject=subject)
            )
        return self._groups[key]

    def subject_exists(self, record_type: str, subject: str) -> bool:
        return bool(self.siblings(record_type, subject))

    def relationship_sources(self, ids: set[str]) -> Rows:
        key = tuple(sorted(ids))
        if not key:
            return {}
        if key not in self._sources:
            self._sources[key] = self.select(RecordQuery(relationship_targets=key))
        return self._sources[key]

    def load_counts(self, ids: set[str]) -> None:
        missing = ids - self._incoming.keys()
        for record_id in missing:
            self._incoming[record_id] = Counter()
        for record in self.relationship_sources(missing).values():
            for kind, target in _edges(record):
                if target in missing:
                    self._incoming[target][kind] += 1

    def count(self, kind: str, record_id: str) -> int:
        self.load_counts({record_id})
        return self._incoming[record_id][kind]

    def is_corrected(self, record_id: str) -> bool:
        return self.count("corrects", record_id) > 0

    def _corrected(self, records: list[Record]) -> set[str]:
        ids = {record["id"] for record in records}
        self.load_counts(ids)
        return {record_id for record_id in ids if self.is_corrected(record_id)}

    def resolve_subject(self, record_type: str, subject: str) -> Record | None:
        records = list(self.siblings(record_type, subject).values())
        return resolve_candidates(records, self._corrected(records))

    def referrers(self, record_type: str, field: str, value: str) -> list[Record]:
        records = [
            record
            for depth in (0, 1)
            for record in self.select(
                RecordQuery(record_types=(record_type,), payload_reference=(field, (value,), depth))
            ).values()
            if record.get("lifecycle_state") != SUPERSEDED
        ]
        corrected = self._corrected(records)
        return [record for record in records if record["id"] not in corrected]


def _edges(record: Record) -> Iterator[tuple[str, JsonValue]]:
    for kind in ("supersedes", "corrects"):
        for target in (record.get("relationships") or {}).get(kind) or []:
            yield kind, target


@dataclass(frozen=True)
class _Reference:
    field: str
    depth: int
    pinned: bool
    targets: tuple[str, ...]
    matches_empty: bool = False

    def values(self, value: JsonValue, depth: int) -> Iterator[str]:
        if depth == 0 and isinstance(value, str) and (value or self.matches_empty):
            yield value
        elif depth and isinstance(value, list):
            for item in value:
                yield from self.values(item, depth - 1)


def _references(schemas: SchemaSet) -> dict[str, set[_Reference]]:
    references: dict[str, set[_Reference]] = {}
    for record_type, definition in schemas.types.items():
        fields = references.setdefault(record_type, set())
        for field, declared in definition.fields.items():
            form: JsonObject = declared
            depth = 0
            while isinstance(nested := form.get("list"), dict):
                form = nested
                depth += 1
            if "ref" in form:
                fields.add(
                    _Reference(field, depth, bool(form.get("pin")), tuple(ref_targets(form)))
                )
    # Composer's reverse lookup compares literal area strings, including empty ones.
    for record_type in ("composer:placement", "composer:product-item", "composer:idea"):
        if record_type in references:
            references[record_type].add(
                _Reference("area", 0, False, ("composer:area",), matches_empty=True)
            )
    if "composer:area" in references:
        references["composer:area"].add(_Reference("replaced_by", 0, False, ("composer:area",)))
    return references


def _outgoing(
    index: SqlIndex, records: list[Record], references: dict[str, set[_Reference]]
) -> set[str]:
    ids: set[str] = set()
    for record in records:
        ids.update(target for _, target in _edges(record) if isinstance(target, str))
        payload = record_payload(record)
        for ref in references.get(record.get("record_type", ""), ()):
            for value in ref.values(payload.get(ref.field), ref.depth):
                if ref.pinned:
                    ids.add(value)
                else:
                    for record_type in ref.targets:
                        ids.update(index.siblings(record_type, value))
    return ids


def _incoming(
    index: SqlIndex,
    subjects: set[SubjectKey],
    ids: set[str],
    references: dict[str, set[_Reference]],
) -> set[str]:
    queries: dict[tuple[str, int, tuple[str, ...]], set[str]] = {}
    for record_type, fields in references.items():
        for ref in fields:
            values = (
                ids
                if ref.pinned
                else {subject for target, subject in subjects if target in ref.targets}
            )
            if values:
                queries.setdefault((ref.field, ref.depth, tuple(sorted(values))), set()).add(
                    record_type
                )
    return {
        record_id
        for (field, depth, values), types in queries.items()
        for record_id in index.select(
            RecordQuery(record_types=tuple(sorted(types)), payload_reference=(field, values, depth))
        )
    }


def _affected(
    index: SqlIndex,
    schemas: SchemaSet,
    counter: int,
    history: int,
    chains: dict[str, list[StoredOp]],
) -> tuple[set[str], set[SubjectKey]]:
    changed = index.select(RecordQuery(changed_after=counter))
    changed_ids = (
        set(changed)
        | set(index.read_errors)
        | set(index.store.deleted_since(counter))
        | set(index.store.history_changed_since(history))
    )
    for record_id in changed_ids:
        chains[record_id] = index.store.read_chain(record_id)
    versions = [
        op["record"]
        for chain in chains.values()
        for op in chain
        if op.get("outcome") == "accepted" and op["record"] is not None
    ] + list(changed.values())

    correction_targets = {
        target
        for record in versions
        for kind, target in _edges(record)
        if kind == "corrects" and isinstance(target, str)
    }
    versions.extend(index.ids(correction_targets).values())
    subjects = {
        (record["record_type"], record["subject"])
        for record in versions
        if "record_type" in record and "subject" in record
    }
    references = _references(schemas)
    ids = changed_ids | correction_targets
    affected = ids | _incoming(index, subjects, ids, references)
    affected.update(index.relationship_sources(ids))
    affected.update(_outgoing(index, versions, references))
    for key in subjects:
        affected.update(index.siblings(*key))
    return affected, subjects


def validate_affected(
    store: Backend, schemas: SchemaSet, counter: int, history: int = 0
) -> ValidationErrors:
    with memoize_stored_revisions():
        index = SqlIndex(store)
        chains: dict[str, list[StoredOp]] = {}
        affected, subjects = _affected(index, schemas, counter, history, chains)
        records = index.ids(affected)
        index.load_counts({record["id"] for record in records.values()})
        errors: ValidationErrors = {}
        for record_id in sorted(affected | index.read_errors.keys()):
            bucket = list(index.read_errors.get(record_id, ()))
            record = records.get(record_id)
            if record is not None:
                bucket.extend(record_errors(schemas, record, index, allow_retired=True))
                for kind, target_id in _edges(record):
                    target = index.get_record(target_id)
                    error = (
                        supersede_edge_error(record, target_id, target)
                        if kind == "supersedes"
                        else correct_edge_error(record, target_id, target)
                    )
                    if error:
                        bucket.append(error)
                for error in (
                    supersede_count_error(record, index.count("supersedes", record["id"])),
                    correct_count_error(record["id"], index.count("corrects", record["id"])),
                ):
                    if error:
                        bucket.append(error)
                validate_append_only_history(store, [record], schemas, bucket)
            ops = chains[record_id] if record_id in chains else store.read_chain(record_id)
            store.check_record_integrity(record_id, ops, bucket)
            errors[record_id] = bucket
        for key in sorted(subjects):
            bucket: list[str] = []
            current_errors(
                list(index.siblings(*key).values()), schemas, lambda _key, bucket=bucket: bucket
            )
            errors[key] = bucket
        return errors
