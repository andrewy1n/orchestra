from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass

from orchestra.canon.errors import RecordShapeError
from orchestra.canon.fields import (
    record_optional_number,
    record_optional_text_list,
    record_required_int,
    record_required_text,
    record_required_text_list,
)
from orchestra.canon.payload_view import payload_field_equals
from orchestra.canon.sections import body_sections
from orchestra.canon.types import Record
from orchestra.conductor.verification.evidence.head_evidence import is_review_check
from orchestra.conductor.verification.repair_outcomes import (
    REPAIR_OUTCOMES as REPAIR_OUTCOMES,
)
from orchestra.conductor.verification.repair_outcomes import (
    REPAIR_PASS_OUTCOMES as REPAIR_PASS_OUTCOMES,
)
from orchestra.config.project_config import ProjectConfig
from orchestra.score.lookups import corrected_ids

REPAIR_PASS_TYPE = "conductor:repair-pass"


@dataclass(frozen=True)
class RepairPass:
    record: Record
    phase: str
    effort: str
    round: int
    base_revision: str
    result_revision: str
    lanes: tuple[str, ...]
    commits: tuple[str, ...]
    failure_fingerprints: tuple[str, ...]
    addressed: tuple[str, ...]
    outcome: str
    duration_s: float | None
    summary: str
    report: str


def review_check_ids(config: ProjectConfig) -> frozenset[str]:
    return frozenset(check.id for check in config.checks.values() if is_review_check(check))


def is_review_failure(fingerprint: str, review_checks: Collection[str]) -> bool:
    source, _, name = fingerprint.partition(":")
    return source == "check" and name.partition(":")[0] in review_checks


def _outcome(record: Record) -> str:
    value = record_required_text(record, "outcome")
    if value not in REPAIR_PASS_OUTCOMES:
        raise RecordShapeError(
            record["id"],
            "outcome",
            "must be repaired, partial, stalled, contract-contradiction or resolved",
        )
    return value


def _sections(record: Record) -> dict[str, str]:
    body: object = record.get("body", "")
    if not isinstance(body, str):
        raise RecordShapeError(record["id"], "body", "must be a string")
    return body_sections(body)


def _summary(record: Record) -> str:
    sections = _sections(record)
    if "Summary" not in sections:
        raise RecordShapeError(record["id"], "body", "missing required section 'Summary'")
    text = sections["Summary"]
    if not text:
        raise RecordShapeError(record["id"], "body", "required section 'Summary' is empty")
    return text


def read_repair_pass(record: Record) -> RepairPass:
    return RepairPass(
        record=record,
        phase=record_required_text(record, "phase"),
        effort=record_required_text(record, "effort"),
        round=record_required_int(record, "round"),
        base_revision=record_required_text(record, "base_revision"),
        result_revision=record_required_text(record, "result_revision"),
        lanes=record_required_text_list(record, "lanes"),
        commits=record_optional_text_list(record, "commits"),
        failure_fingerprints=record_required_text_list(record, "failure_fingerprints"),
        addressed=record_optional_text_list(record, "addressed"),
        outcome=_outcome(record),
        duration_s=record_optional_number(record, "duration_s"),
        summary=_summary(record),
        report=_sections(record).get("Repair report", ""),
    )


def _repair_order(repair: RepairPass) -> tuple[int, str]:
    return (repair.round, repair.record["id"])


def phase_repair_passes(records: Sequence[Record], phase: str) -> list[RepairPass]:
    corrected = corrected_ids(records, snapshot=False)
    passes = [
        read_repair_pass(record)
        for record in records
        if record["id"] not in corrected
        and record["record_type"] == REPAIR_PASS_TYPE
        and payload_field_equals(record, "phase", phase)
    ]
    return sorted(passes, key=_repair_order)
