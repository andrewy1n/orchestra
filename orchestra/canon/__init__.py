"""Git-backed typed record store."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from orchestra.canon.types import JsonObject, JsonValue, Record, get_string

__all__ = ["JsonObject", "JsonValue", "Record", "get_string", "record_payload"]

__version__ = "0.1.0"


def __getattr__(name: str) -> object:
    if name in {"JsonObject", "JsonValue", "Record", "get_string"}:
        from orchestra.canon import types

        return getattr(types, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def record_payload(record: Record | JsonObject) -> JsonObject:
    payload = record.get("payload")
    return payload if isinstance(payload, dict) else {}
