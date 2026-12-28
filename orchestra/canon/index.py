"""Lookup tables over a record set: ids and subjects."""

from __future__ import annotations

from collections.abc import Iterable

from orchestra.canon.field_values import field_value
from orchestra.canon.types import Record

SUPERSEDED = "superseded"


class RecordIndex:
    def __init__(self, records: Iterable[Record] = ()) -> None:
        self.by_id: dict[str, Record] = {}
        self.by_subject: dict[tuple[str, str], list[Record]] = {}
        self.by_type: dict[str, list[Record]] = {}
        self.corrected: set[str] = set()
        for record in records:
            self.add(record)

    def add(self, record: Record) -> None:
        self.by_id[record["id"]] = record
        record_type = record.get("record_type", "")
        self.by_type.setdefault(record_type, []).append(record)
        key = (record_type, record.get("subject", ""))
        self.by_subject.setdefault(key, []).append(record)
        self.corrected.update((record.get("relationships") or {}).get("corrects") or [])

    def siblings(self, record_type: str, subject: str) -> dict[str, Record]:
        return {record["id"]: record for record in self.by_subject.get((record_type, subject), [])}

    def is_corrected(self, record_id: str) -> bool:
        return record_id in self.corrected

    def subject_exists(self, record_type: str, subject: str) -> bool:
        return bool(self.by_subject.get((record_type, subject)))

    def resolve_subject(self, record_type: str, subject: object) -> Record | None:
        """The latest record of the type with the subject, by recorded_at.

        Superseded and corrected records give way to their successors, which
        can share a timestamp with them.
        """
        # Hashable malformed subjects miss; unhashable ones retain the lookup TypeError.
        candidates = self.by_subject.get((record_type, subject)) or []  # pyright: ignore[reportArgumentType]
        return resolve_candidates(candidates, self.corrected)

    def get_record(self, record_id: str) -> Record | None:
        return self.by_id.get(record_id)

    def referrers(self, record_type: str, field: str, value: str) -> list[Record]:
        return [
            item
            for item in self.of_type(record_type)
            if item.get("lifecycle_state") != SUPERSEDED
            and item["id"] not in self.corrected
            and (
                (found := field_value(item, field)) == value
                or (isinstance(found, list) and value in found)
            )
        ]

    def of_type(self, record_type: str) -> list[Record]:
        return list(self.by_type.get(record_type, []))


def resolve_candidates(candidates: list[Record], corrected: set[str]) -> Record | None:
    live = [
        record
        for record in candidates
        if record.get("lifecycle_state") != SUPERSEDED and record["id"] not in corrected
    ]
    return max(
        live or candidates, key=lambda r: (r.get("recorded_at") or "", r["id"]), default=None
    )
