from __future__ import annotations

from dataclasses import dataclass

from orchestra.canon import record_payload
from orchestra.canon.check_run import CheckResult, CheckRun, read_check_run
from orchestra.canon.fields import (
    optional_blank_text,
    optional_bool,
    optional_text_list,
    required_text,
)
from orchestra.canon.types import Record

__all__ = [
    "CheckResult",
    "CheckRun",
    "EvidenceBinding",
    "Finding",
    "LevelRun",
    "read_check_run",
    "read_evidence_binding",
    "read_finding",
    "read_level_run",
]


@dataclass(frozen=True)
class LevelRun:
    check: str
    subject: str
    trigger: str | None
    result: CheckResult
    revision: str
    duration_s: float | None
    flaky: bool
    reused: bool


@dataclass(frozen=True)
class Finding:
    id: str
    claim: str
    basis: str
    invalidated_when: str
    effort: str | None
    needs: str
    phase: str | None
    resolution_note: str | None
    severity: str | None
    contradicted_by: tuple[str, ...]
    record: Record
    area: str | None = None


@dataclass(frozen=True)
class EvidenceBinding:
    id: str
    observation_id: str
    claim_id: str
    base_rev: str
    head_rev: str
    effort: str | None
    retired: bool
    record: Record


def read_level_run(record: Record, write_order: int) -> LevelRun | None:
    run = read_check_run(record, write_order)
    if run.check is None:
        return None
    return LevelRun(
        check=run.check,
        subject=record["subject"],
        trigger=run.trigger,
        result=run.result,
        revision=run.revision,
        duration_s=run.duration_s,
        flaky=run.flaky is True,
        reused=run.reused_from is not None,
    )


def read_finding(record: Record) -> Finding:
    payload = record_payload(record)
    return Finding(
        id=record["id"],
        claim=required_text(record, payload, "claim"),
        basis=required_text(record, payload, "basis"),
        invalidated_when=required_text(record, payload, "invalidated_when"),
        effort=optional_blank_text(record, payload, "effort"),
        needs=required_text(record, payload, "needs"),
        phase=optional_blank_text(record, payload, "phase"),
        resolution_note=optional_blank_text(record, payload, "resolution_note"),
        severity=optional_blank_text(record, payload, "severity"),
        contradicted_by=optional_text_list(record, payload, "contradicted_by"),
        record=record,
        area=optional_blank_text(record, payload, "area"),
    )


def read_evidence_binding(record: Record) -> EvidenceBinding:
    payload = record_payload(record)
    return EvidenceBinding(
        id=record["id"],
        observation_id=required_text(record, payload, "observation_id"),
        claim_id=required_text(record, payload, "claim_id"),
        base_rev=required_text(record, payload, "base_rev"),
        head_rev=required_text(record, payload, "head_rev"),
        effort=optional_blank_text(record, payload, "effort"),
        retired=optional_bool(record, payload, "retired") is True,
        record=record,
    )
