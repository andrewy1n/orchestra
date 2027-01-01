from __future__ import annotations

import calendar
import re

from orchestra.canon import record_payload
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.types import JsonObject, JsonValue, Record

_ZONED_TIME = re.compile(
    r"(\d{4})-(\d\d)-(\d\d)T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{3}(?:\d{3})?)?"
    r"(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)",
    re.ASCII,
)


def with_fields(record: Record, **updates: JsonValue) -> Record:
    return {**record, "payload": {**record["payload"], **updates}}


def _is_text(value: object) -> bool:
    return isinstance(value, str)


def _is_object(value: object) -> bool:
    return isinstance(value, dict)


def _is_relationships(value: object) -> bool:
    return isinstance(value, dict) and all(
        isinstance(targets, list) and all(isinstance(target, str) for target in targets)  # pyright: ignore[reportUnknownVariableType] -- stored JSON has unknown element types
        for targets in value.values()  # pyright: ignore[reportUnknownVariableType] -- stored JSON has unknown value types
    )


def _is_zoned_time(text: str) -> bool:
    found = _ZONED_TIME.fullmatch(text)
    if found is None:
        return False
    year, month, day = (int(part) for part in found.group(1, 2, 3))
    return year >= 1 and 1 <= month <= 12 and 1 <= day <= calendar.monthrange(year, month)[1]


def envelope_fault(record: Record, record_id: str) -> RecordShapeError | None:
    """Return the first envelope fault, named by the id the store holds the record under."""
    for field in ("id", "record_type", "subject", "lifecycle_state", "recorded_at"):
        if not _is_text(record.get(field)):
            return RecordShapeError(record_id, field, "must be a string")
    if not _is_object(record.get("payload")):
        return RecordShapeError(record_id, "payload", "must be an object")
    if not _is_relationships(record.get("relationships")):
        return RecordShapeError(record_id, "relationships", "must be an object of record id lists")
    if "body" in record and not _is_text(record.get("body")):
        return RecordShapeError(record_id, "body", "must be a string")
    if not _is_zoned_time(record["recorded_at"]):
        return RecordShapeError(record_id, "recorded_at", "must be an ISO 8601 time with a zone")
    return None


def text_fault(record: Record, fields: tuple[str, ...]) -> RecordShapeError | None:
    """Return the fault of the first listed payload field that is present and not a string."""
    for field in fields:
        if field in record["payload"] and not _is_text(record["payload"][field]):
            return RecordShapeError(record["id"], field, "must be a string")
    return None


def corrected_targets(record: Record) -> list[str]:
    """Return the ids the record corrects, or none when its relationships are malformed."""
    relationships = record.get("relationships")
    if not _is_object(relationships) or "corrects" not in relationships:
        return []
    if not _is_relationships(relationships):
        return []
    return relationships["corrects"]


def required_text(record: Record, payload: JsonObject, field: str) -> str:
    if field not in payload:
        raise RecordShapeError(record["id"], field, "is required")
    value = payload[field]
    if not isinstance(value, str):
        raise RecordShapeError(record["id"], field, "must be a string")
    return value


def optional_text(record: Record, payload: JsonObject, field: str) -> str | None:
    if field not in payload:
        return None
    value = payload[field]
    if not isinstance(value, str):
        raise RecordShapeError(record["id"], field, "must be a string")
    if not value:
        raise RecordShapeError(record["id"], field, "must not be empty")
    return value


def required_int(record: Record, payload: JsonObject, field: str) -> int:
    if field not in payload:
        raise RecordShapeError(record["id"], field, "is required")
    value = payload[field]
    if isinstance(value, bool) or not isinstance(value, int):
        raise RecordShapeError(record["id"], field, "must be an integer")
    return value


def optional_bool(record: Record, payload: JsonObject, field: str) -> bool | None:
    if field not in payload:
        return None
    value = payload[field]
    if not isinstance(value, bool):
        raise RecordShapeError(record["id"], field, "must be a boolean")
    return value


def optional_blank_text(record: Record, payload: JsonObject, field: str) -> str | None:
    if field not in payload:
        return None
    value = payload[field]
    if not isinstance(value, str):
        raise RecordShapeError(record["id"], field, "must be a string")
    return value or None


def optional_text_list(record: Record, payload: JsonObject, field: str) -> tuple[str, ...]:
    if field not in payload:
        return ()
    value = payload[field]
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise RecordShapeError(record["id"], field, "must be a list of strings")
    return tuple(item for item in value if isinstance(item, str))


def record_required_text(record: Record, field: str) -> str:
    return required_text(record, record_payload(record), field)


def record_optional_text(record: Record, field: str) -> str | None:
    return optional_text(record, record_payload(record), field)


def record_optional_blank_text(record: Record, field: str) -> str | None:
    return optional_blank_text(record, record_payload(record), field)


def record_required_int(record: Record, field: str) -> int:
    return required_int(record, record_payload(record), field)


def record_optional_number(record: Record, field: str) -> float | None:
    payload = record_payload(record)
    if field not in payload:
        return None
    value = payload[field]
    if isinstance(value, bool):
        raise RecordShapeError(record["id"], field, "must be a number")
    if isinstance(value, int | float):
        return float(value)
    raise RecordShapeError(record["id"], field, "must be a number")


def record_required_text_list(record: Record, field: str) -> tuple[str, ...]:
    payload = record_payload(record)
    if field not in payload:
        raise RecordShapeError(record["id"], field, "is required")
    return optional_text_list(record, payload, field)


def record_optional_text_list(record: Record, field: str) -> tuple[str, ...]:
    return optional_text_list(record, record_payload(record), field)
