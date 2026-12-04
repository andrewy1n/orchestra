from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from orchestra.canon import record_payload
from orchestra.canon.types import JsonObject, Record


@dataclass(frozen=True)
class FindingFacts:
    claim: str
    needs: str


class RecordShapeError(ValueError):
    def __init__(self, record_id: str, field: str) -> None:
        super().__init__(f"record {record_id}: required field {field!r} is missing or not text")
        self.record_id = record_id
        self.field = field


def _optional_text(payload: JsonObject, key: str) -> str:
    value = payload.get(key)
    return value if isinstance(value, str) else ""


def required_text(record: Record, key: str) -> str:
    value = record_payload(record).get(key)
    if not isinstance(value, str):
        raise RecordShapeError(record["id"], key)
    return value


def finding_facts(record: Record) -> FindingFacts:
    return FindingFacts(claim=required_text(record, "claim"), needs=required_text(record, "needs"))


def observation_text(record: Record) -> str:
    return _optional_text(record_payload(record), "what_was_observed")


def check_run_signature(payload: Mapping[str, object]) -> object:
    return payload.get("signature")


def with_signature(payload: JsonObject, signature: str) -> JsonObject:
    return {**payload, "signature": signature}
