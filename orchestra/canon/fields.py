from __future__ import annotations

from orchestra.canon.errors import RecordShapeError
from orchestra.canon.types import JsonObject, JsonValue, Record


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


def require_envelope(record: Record) -> None:
    if not _is_text(record.get("subject")):
        raise RecordShapeError(record["id"], "subject", "must be a string")
    if not _is_object(record.get("payload")):
        raise RecordShapeError(record["id"], "payload", "must be an object")
    if not _is_relationships(record.get("relationships")):
        raise RecordShapeError(
            record["id"], "relationships", "must be an object of record id lists"
        )


def require_text_where_present(record: Record, fields: tuple[str, ...]) -> None:
    for field in fields:
        if field in record["payload"]:
            required_text(record, record["payload"], field)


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
