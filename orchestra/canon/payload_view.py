from __future__ import annotations

from orchestra.canon import record_payload
from orchestra.canon.types import JsonObject, JsonValue, Record, get_list


def payload_field_equals(record: Record, field: str, expected: str) -> bool:
    return record_payload(record).get(field) == expected


def payload_list_contains(record: Record, field: str, expected: str) -> bool:
    values = get_list(record_payload(record), field)
    return values is not None and expected in values


def payload_field(record: Record, field: str) -> JsonValue | None:
    return record_payload(record).get(field)


def payload_items(record: Record) -> list[tuple[str, JsonValue]]:
    return list(record_payload(record).items())


def has_payload_object(record: Record | JsonObject) -> bool:
    return isinstance(record.get("payload"), dict)
