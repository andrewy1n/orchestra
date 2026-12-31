"""Clear a contract contradiction after a human fixes its cause."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.derive import attach_derived_all
from orchestra.canon.errors import StoreError
from orchestra.canon.job import refuse_job_write
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.canon.validation import ValidationError
from orchestra.conductor.verification.repair_outcomes import RESOLVED_OUTCOME
from orchestra.conductor.verification.repair_pass import REPAIR_PASS_TYPE, RepairPass
from orchestra.score.lookups import record_order
from orchestra.score.planning.blueprint import current_blueprint_record
from orchestra.score.planning.phase import current_phase_model
from orchestra.stage.deliver.job import driver_lock
from orchestra.stage.deliver.preflight import Refused
from orchestra.stage.deliver.verify_loop import contradiction_passes


@dataclass(frozen=True)
class ResolvedContradiction:
    record_ids: tuple[str, ...]
    rounds: tuple[int, ...]


def _ordered(project: Project) -> list[Record]:
    records = project.records()
    return sorted(attach_derived_all(records, project.derived(records)), key=record_order)


def _records_since_the_blueprint(project: Project, phase: str) -> list[Record]:
    records = _ordered(project)
    if current_phase_model(phase, records) is None:
        raise Refused(f"phase {phase!r} not found")
    blueprint = current_blueprint_record(records, phase)
    if blueprint is None:
        raise Refused(f"phase {phase!r} has no active score:blueprint; run `plan {phase}` first")
    planned = next(
        (index for index, record in enumerate(records) if record["id"] == blueprint["id"]),
        None,
    )
    if planned is None:
        raise Refused(f"phase {phase!r} has no active score:blueprint; run `plan {phase}` first")
    return records[planned + 1 :]


def _resolution_body(done: RepairPass) -> str:
    report = f"\n## Repair report\n\n{done.report}\n" if done.report else ""
    return (
        "## Summary\n\n"
        f"A human resolved the contract contradiction. The repair round reported: {done.summary}\n"
        f"{report}"
    )


def resolve_contradiction(project: Project, repo: Path, phase: str) -> ResolvedContradiction:
    """Correct every live contract-contradiction pass since the current blueprint."""
    refuse_job_write(project.store_path)
    with driver_lock(repo, phase):
        found = contradiction_passes(_records_since_the_blueprint(project, phase), phase)
        if not found:
            raise Refused(f"phase {phase!r} has no active contract contradiction")
        record_ids: list[str] = []
        rounds: list[int] = []
        try:
            for done in found:
                corrected = project.correct(
                    done.record["id"],
                    record_type=REPAIR_PASS_TYPE,
                    payload={"outcome": RESOLVED_OUTCOME},
                    body=_resolution_body(done),
                    expected_revision=done.record["revision"],
                )
                record_ids.append(corrected["record"]["id"])
                rounds.append(done.round)
        except (StoreError, ValidationError) as error:
            if record_ids:
                raise RuntimeError(
                    f"resolved {len(record_ids)} of {len(found)} contract contradictions, "
                    f"then failed: {error}"
                ) from error
            raise
        return ResolvedContradiction(tuple(record_ids), tuple(rounds))
