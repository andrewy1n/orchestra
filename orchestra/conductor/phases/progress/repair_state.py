"""The one place that derives the stage of a repair from its evidence and the state of its phase.

The dashboard, the commands and the needs-you list read the stage here. They do not guess it.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from orchestra.canon.lifecycle import is_inactive
from orchestra.canon.types import Record
from orchestra.conductor.landing.gate import sign_off_covers
from orchestra.conductor.landing.landing import latest_landing, phase_place
from orchestra.conductor.verification.evidence.revision import revision_matches
from orchestra.conductor.verification.repair_proof import (
    PROOF_METHOD,
    Covers,
    failed_proof_note,
    latest_proof,
    sign_off_status,
    sign_offs,
)
from orchestra.score.lookups import current_phases
from orchestra.score.planning.phase import Phase, read_phase
from orchestra.score.planning.repair import REPAIR_TYPE, Repair, read_repair

Stage = Literal["needs-you", "needs-repro", "ready", "fixing", "closed"]
STAGES: tuple[Stage, ...] = ("needs-you", "needs-repro", "ready", "fixing", "closed")

CoversFor = Callable[[Phase, str], Covers]


@dataclass(frozen=True)
class RepairStage:
    repair: str
    stage: Stage
    reason: str
    phase: str | None
    proof_failure: str | None


def _exact(_phase: Phase, head: str) -> Covers:
    return lambda revision: revision_matches(revision, head)


def linked_phase(repair: Repair, records: Sequence[Record]) -> Phase | None:
    """The phase that fixes the repair: an unfinished one before a finished one."""
    found = [
        phase
        for record in current_phases(records).values()
        if not is_inactive(record["lifecycle_state"])
        and repair.subject in (phase := read_phase(record)).repairs
    ]
    open_phases = [phase for phase in found if phase.record["lifecycle_state"] != "done"]
    chosen = open_phases or found
    return max(chosen, key=lambda phase: phase.ordinal) if chosen else None


def _sign_off_pending(
    repair: Repair, phase: Phase, records: Sequence[Record], covers_for: CoversFor
) -> str | None:
    if repair.proof == PROOF_METHOD:
        return None
    landing = latest_landing(records, phase.subject)
    if landing is None or not landing.published or not landing.head_sha:
        return None
    status = sign_off_status(
        repair,
        sign_offs(records, phase.subject, repair.subject),
        covers_for(phase, landing.head_sha),
    )
    return None if status.holds else status.detail


def repair_stage(
    repair: Repair, records: Sequence[Record], *, covers_for: CoversFor = _exact
) -> RepairStage:
    """The stage of one repair. `covers_for` says which sign-off revisions cover a head.

    A record that cannot be read raises an error that names it.
    """
    name = repair.subject
    phase = linked_phase(repair, records)
    note = (
        failed_proof_note(latest_proof(records, phase.subject, name))
        if phase is not None and repair.proof == PROOF_METHOD
        else None
    )

    def stage(kind: Stage, reason: str = "") -> RepairStage:
        return RepairStage(name, kind, reason, phase.subject if phase else None, note)

    if repair.resolution is not None:
        return RepairStage(
            name, "closed", repair.resolution, phase.subject if phase else None, None
        )
    if repair.exception is not None and repair.exception_approved_by is None:
        return stage("needs-you", "the exception is not approved")
    if phase is not None:
        state = phase.record["lifecycle_state"]
        if state == "done":
            if repair.source.startswith("check:") and repair.merge_commit is not None:
                return stage(
                    "fixing", f"waiting for {repair.source.removeprefix('check:')} on main"
                )
            return stage("needs-you", "the phase merged without a valid proof or sign-off")
        if state == "in_progress":
            pending = _sign_off_pending(repair, phase, records, covers_for)
            return stage("needs-you", pending) if pending else stage("fixing")
    if repair.repro is None and repair.exception is None:
        return stage("needs-repro")
    return stage("ready")


def descent_covers(store: Path) -> CoversFor:
    """The sign-off rule of the merge: the same head, or only base changes after the sign-off."""

    def covers_for(phase: Phase, head: str) -> Covers:
        def covers(revision: str) -> bool:
            if revision_matches(revision, head):
                return True
            return sign_off_covers(phase_place(phase, store), head)(revision)

        return covers

    return covers_for


def repair_stages(
    records: Sequence[Record], *, covers_for: CoversFor = _exact
) -> dict[str, RepairStage]:
    """The stage of every active repair, by slug."""
    stages: dict[str, RepairStage] = {}
    for record in records:
        if record["record_type"] != REPAIR_TYPE or record["lifecycle_state"] != "active":
            continue
        repair = read_repair(record)
        stages[repair.subject] = repair_stage(repair, records, covers_for=covers_for)
    return stages
