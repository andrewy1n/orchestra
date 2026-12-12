from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from orchestra.canon import record_payload
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.fields import optional_blank_text, optional_text_list, required_text
from orchestra.canon.typed_cache import cache_typed_record
from orchestra.canon.types import JsonObject, JsonValue, Record

ACCEPTANCE_TYPE = "score:acceptance"

_PLAN_FIELDS = ("requirement", "requirements", "method", "verify_command")
_ORACLE_FIELDS = ("method", "oracle_policy", "test_ids", "oracle_hashes")


@dataclass(frozen=True)
class Acceptance:
    id: str
    subject: str
    phase: str | None
    effort: str
    requirement: str | None
    requirements: tuple[str, ...]
    listed_requirements: tuple[str, ...] | None
    uses_requirement_list: bool
    method: Literal["tdd", "check", "manual"]
    oracle_policy: Literal["none", "frozen"] | None
    test_ids: tuple[str, ...] | None
    oracle_hashes: tuple[str, ...] | None
    claim: str | None
    verify_command: str
    criteria: str | None
    record: Record

    def plan_fields(self) -> dict[str, JsonValue]:
        """The stored task-plan fields; an absent field stays absent so fingerprints hold."""
        return self._stored(_PLAN_FIELDS)

    def oracle_fields(self) -> dict[str, JsonValue]:
        """The stored oracle fields; the oracle policy depends on which keys are present."""
        return self._stored(_ORACLE_FIELDS)

    def _stored(self, fields: tuple[str, ...]) -> dict[str, JsonValue]:
        payload = record_payload(self.record)
        return {key: payload[key] for key in fields if key in payload}


def _method(record: Record, payload: JsonObject) -> Literal["tdd", "check", "manual"]:
    value = required_text(record, payload, "method")
    if value == "tdd" or value == "check" or value == "manual":
        return value
    raise RecordShapeError(record["id"], "method", "must be tdd, check or manual")


def _oracle_policy(record: Record, payload: JsonObject) -> Literal["none", "frozen"] | None:
    value = optional_blank_text(record, payload, "oracle_policy")
    if value is None or value == "none" or value == "frozen":
        return value
    raise RecordShapeError(record["id"], "oracle_policy", "must be none or frozen")


def _present_list(record: Record, payload: JsonObject, field: str) -> tuple[str, ...] | None:
    return optional_text_list(record, payload, field) if field in payload else None


def acceptance_phase(record: Mapping[str, JsonValue] | Record) -> str | None:
    """The phase alone, for a caller that may hold an acceptance without its required fields."""
    payload = record.get("payload")
    if not isinstance(payload, dict) or "phase" not in payload:
        return None
    value = payload["phase"]
    if not isinstance(value, str):
        raise RecordShapeError(str(record.get("id")), "phase", "must be a string")
    return value or None


@cache_typed_record(Acceptance)
def read_acceptance(record: Record) -> Acceptance:
    payload = record_payload(record)
    effort = required_text(record, payload, "effort")
    method = _method(record, payload)
    verify_command = required_text(record, payload, "verify_command")
    listed = tuple(item for item in optional_text_list(record, payload, "requirements") if item)
    single = optional_blank_text(record, payload, "requirement")
    uses_list = bool(payload.get("requirements"))
    requirements = listed if uses_list else (single,) if single else ()
    return Acceptance(
        id=record["id"],
        subject=record["subject"],
        phase=optional_blank_text(record, payload, "phase"),
        effort=effort,
        requirement=single,
        requirements=requirements,
        listed_requirements=requirements if "requirements" in payload else None,
        uses_requirement_list=uses_list,
        method=method,
        oracle_policy=_oracle_policy(record, payload),
        test_ids=_present_list(record, payload, "test_ids"),
        oracle_hashes=_present_list(record, payload, "oracle_hashes"),
        claim=optional_blank_text(record, payload, "claim"),
        verify_command=verify_command,
        criteria=optional_blank_text(record, payload, "criterion"),
        record=record,
    )
