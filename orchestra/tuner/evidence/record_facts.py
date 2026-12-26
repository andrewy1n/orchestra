from __future__ import annotations

from dataclasses import dataclass

from orchestra.canon import record_payload
from orchestra.canon.types import JsonObject, Record
from orchestra.tools.errors import OrchestraError


@dataclass(frozen=True)
class FindingFacts:
    claim: str
    needs: str


@dataclass(frozen=True)
class QuarantineFacts:
    check: str
    reason: str
    approver: str
    expires: str
    signed_by: str
    signature: str = ""


class RecordShapeError(OrchestraError, ValueError):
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


def quarantine_facts(record: Record) -> QuarantineFacts:
    return quarantine_payload_facts(record_payload(record))


def quarantine_payload_facts(payload: JsonObject) -> QuarantineFacts:
    return QuarantineFacts(
        check=_optional_text(payload, "check"),
        reason=_optional_text(payload, "reason"),
        approver=_optional_text(payload, "approver"),
        expires=_optional_text(payload, "expires"),
        signed_by=_optional_text(payload, "signed_by"),
        signature=_optional_text(payload, "signature"),
    )


def finding_facts(record: Record) -> FindingFacts:
    return FindingFacts(claim=required_text(record, "claim"), needs=required_text(record, "needs"))


def observation_text(record: Record) -> str:
    return _optional_text(record_payload(record), "what_was_observed")


def with_signature(payload: JsonObject, signature: str) -> JsonObject:
    return {**payload, "signature": signature}


def check_run_level_subject(payload: JsonObject) -> str:
    check = _optional_text(payload, "check")
    criterion = _optional_text(payload, "criterion_id")
    subject = criterion.removesuffix(f"-{check}")
    if not check or not _optional_text(payload, "revision") or subject == criterion:
        return ""
    return subject


def check_run_revision(payload: JsonObject) -> str:
    return _optional_text(payload, "revision")
