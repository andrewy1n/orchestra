from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from orchestra.canon import record_payload
from orchestra.canon.check_run import read_check_run
from orchestra.canon.types import Record
from orchestra.canon.workspace import Access, Workspace
from orchestra.conductor.landing.landing import LANDING, PROOF_PACKET, latest_landing, proof_packet
from orchestra.metrics.instants import parse_instant
from orchestra.metrics.ops import PHASE_TYPE, PhaseIndex, open_index
from orchestra.score.lookups import current_version, latest_record, records_of_type
from orchestra.score.planning.phase import Phase, read_phase

CHECK_RUN = "tuner:check-run"
QUESTION = "score:continuity-question"
STEP_REVIEW = "score:step-review"
AMENDMENT = "tuner:oracle-amendment"


@dataclass(frozen=True)
class PhaseRow:
    phase: str
    effort: str
    weight: str | None
    tasks: int
    landing_time: str | None
    landing_source: str | None
    elapsed_seconds: float | None
    review_rounds: int = 0
    failed_check_runs: int = 0
    human_decisions: int = 0
    repairs_by_cause: dict[str, int] = field(default_factory=dict)
    operations_per_task: float | None = None
    missing: dict[str, str] = field(default_factory=dict)


def _text(record: Record, key: str) -> str:
    value = record_payload(record).get(key)
    return value if isinstance(value, str) else ""


def _landing(
    records: list[Record], phase: Phase, check_runs: list[Record]
) -> tuple[str, str] | None:
    landing = latest_landing(records, phase.subject)
    if landing is not None:
        return landing.recorded_at, LANDING
    packet = proof_packet(records, phase)
    if packet is not None:
        return packet.recorded_at, PROOF_PACKET
    check = latest_record(check_runs)
    if check is not None:
        return check["recorded_at"], CHECK_RUN
    return None


def _human_decisions(records: list[Record]) -> int:
    total = 0
    for r in records:
        kind = r["record_type"]
        if kind == QUESTION:
            total += bool(_text(r, "answer"))
        elif kind == STEP_REVIEW:
            total += _text(r, "authority") == "user-approval"
        elif kind == AMENDMENT:
            total += 1
    return total


def _row(index: PhaseIndex, phase_model: Phase) -> PhaseRow:
    phase = phase_model.subject
    weight = phase_model.weight
    tasks = index.tasks(phase)
    members = index.members(phase)
    check_runs = [r for r in members.values() if r["record_type"] == CHECK_RUN]
    missing: dict[str, str] = {}
    if weight is None:
        missing["weight"] = "the phase record has no weight"
    landed = _landing(index.records, phase_model, check_runs)
    landing_time = landed[0] if landed else None
    landing_source = landed[1] if landed else None
    if landed is None:
        missing["landing_time"] = "no landing record, proof packet or check-run for the phase"
    specs = [r["recorded_at"] for r in index.specifications(phase)]
    elapsed: float | None = None
    if not specs:
        missing["elapsed_seconds"] = "the phase has no specification record"
    elif landing_time is None:
        missing["elapsed_seconds"] = "the landing time is missing"
    else:
        elapsed = (parse_instant(landing_time) - parse_instant(min(specs))).total_seconds()
    operations_per_task: float | None = None
    if not tasks:
        missing["operations_per_task"] = "the phase has no tasks"
    else:
        operations_per_task = sum(index.operations(members).values()) / len(tasks)
    return PhaseRow(
        phase=phase,
        effort=phase_model.effort,
        weight=weight,
        tasks=len(tasks),
        landing_time=landing_time,
        landing_source=landing_source,
        elapsed_seconds=elapsed,
        review_rounds=index.review_rounds(phase),
        failed_check_runs=sum(1 for r in check_runs if read_check_run(r).result == "fail"),
        human_decisions=_human_decisions(index.phase_records(phase)),
        repairs_by_cause=dict(Counter(_text(r, "cause") for r in index.repairs(phase))),
        operations_per_task=operations_per_task,
        missing=missing,
    )


def build_phase_rows(directory: Path, *, effort: str | None = None) -> list[PhaseRow]:
    project = Workspace.resolve(directory, access=Access.READ).open()
    with open_index(project) as index:
        slugs = dict.fromkeys(r["subject"] for r in records_of_type(index.records, PHASE_TYPE))
        current = (current_version(PHASE_TYPE, slug, index.records) for slug in slugs)
        phases = (read_phase(record) if record is not None else None for record in current)
        return [
            _row(index, p)
            for p in phases
            if p is not None
            and p.record["lifecycle_state"] == "done"
            and (effort is None or p.effort == effort)
        ]
