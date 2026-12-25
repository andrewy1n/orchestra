from __future__ import annotations

from orchestra.canon import record_payload
from orchestra.canon.types import JsonValue, Record, get_list


def payload_field_equals(record: Record, field: str, expected: str) -> bool:
    return record_payload(record).get(field) == expected


def payload_list_contains(record: Record, field: str, expected: str) -> bool:
    values = get_list(record_payload(record), field)
    return values is not None and expected in values


def payload_field(record: Record, field: str) -> JsonValue | None:
    return record_payload(record).get(field)


def payload_items(record: Record) -> list[tuple[str, JsonValue]]:
    return list(record_payload(record).items())


def payload_changed(old: Record, new: Record) -> bool:
    return _stored_payload(old.get("payload")) != _stored_payload(new.get("payload"))


def payload_repaired(old: Record, successor: Record) -> Record:
    repaired = Record(**old)
    if not _is_object(old.get("payload")):
        repaired["payload"] = successor["payload"]
    return repaired


def _is_object(value: object) -> bool:
    return isinstance(value, dict)


def _stored_payload(payload: object) -> object:
    return {} if payload is None else payload
