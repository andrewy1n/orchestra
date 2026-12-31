"""Repair views and head-bound sign-off."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from dashboard.backend.server.schemas import RepairDetail, RepairEvidence, RepairGroup, RepairPhase
from orchestra.canon.check_run import CHECK_RUN_TYPE, CheckRun
from orchestra.canon.check_run import read_check_run as recorded_check
from orchestra.canon.project import Project
from orchestra.canon.query import order_by_recorded_at
from orchestra.canon.types import Record
from orchestra.composer.records import AREA, PLACEMENT, current_placements, read_area
from orchestra.conductor.landing.landing import latest_landing
from orchestra.conductor.phases.progress.repair_state import (
    STAGES,
    descent_covers,
    linked_phase,
    repair_stage,
)
from orchestra.conductor.verification.repair_proof import latest_proof, sign_offs
from orchestra.conductor.verification.repair_records import sign_off
from orchestra.score.lookups import prepare_records
from orchestra.score.planning.repair import REPAIR_TYPE, Repair, read_repair
from orchestra.tools.hash_route import hash_route
from orchestra.tuner.evidence.evidence_facts import FINDING_TYPE
from orchestra.tuner.evidence.records import read_finding
from orchestra.views.read.store import (
    ModelError,
    ModelNotFoundError,
    catalog_records,
    get_record,
)

_GROUP_TITLES = ("Needs you", "Needs a repro", "Ready to fix", "Being fixed", "Closed")
_STAGE_TITLES = dict(zip(STAGES, _GROUP_TITLES, strict=True))


def _evidence(run: CheckRun) -> RepairEvidence:
    return RepairEvidence(
        revision=run.revision,
        result=run.result,
        output=(run.record.get("body") or "").removeprefix(f"$ {run.runner}\n\n"),
        command=run.runner,
        signed_by=run.signed_by if run.method == "manual" else None,
    )


def _read_evidence(project: Project, reference: str, kind: str) -> Record:
    try:
        return get_record(project, reference, kind)
    except ModelNotFoundError as exc:
        raise ModelError(f"Cannot read repair evidence {reference!r}: {exc}") from exc


def _detail(
    project: Project,
    records: Sequence[Record],
    repair: Repair,
    placements: Mapping[str, str],
    areas: Mapping[str, str],
) -> RepairDetail:
    phase = linked_phase(repair, records)
    stage = repair_stage(repair, records, covers_for=descent_covers(project.project_root))
    landing = latest_landing(records, phase.subject) if phase else None
    proof = latest_proof(records, phase.subject, repair.subject) if phase else None
    signed = sign_offs(records, phase.subject, repair.subject) if phase else []
    repro = (
        _evidence(recorded_check(_read_evidence(project, repair.repro, CHECK_RUN_TYPE)))
        if repair.repro
        else None
    )
    head = (
        landing.head_sha
        if stage.stage == "needs-you"
        and phase is not None
        and phase.record["lifecycle_state"] == "in_progress"
        and repair.proof != "regression"
        and (repair.exception is None or repair.exception_approved_by is not None)
        and landing is not None
        and landing.published
        else None
    )
    area = repair.area or placements.get(repair.effort or "", "")
    return RepairDetail(
        slug=repair.subject,
        title=repair.title,
        area=area,
        area_title=areas.get(area, area or "Unassigned"),
        source=repair.source,
        recorded_at=repair.record["recorded_at"],
        stage=stage.stage,
        stage_title=_STAGE_TITLES[stage.stage],
        reason=stage.proof_failure or repair.resolution_reason or stage.reason,
        observed=repair.observed,
        expected=repair.expected,
        repro=repro,
        cause=read_finding(_read_evidence(project, repair.cause, FINDING_TYPE)).claim
        if repair.cause
        else None,
        phase=RepairPhase(
            subject=phase.subject,
            title=phase.title or phase.subject,
            state=phase.record["lifecycle_state"],
            href=hash_route("phase", phase.effort, phase.subject),
        )
        if phase
        else None,
        proof=repair.proof,
        regression_test=repair.regression_test,
        before=RepairEvidence(
            revision=proof.base_commit,
            result=proof.base_outcome,
            output=proof.base_output,
        )
        if proof
        else repro,
        after=RepairEvidence(
            revision=proof.head,
            result=proof.head_outcome,
            output=proof.head_output,
        )
        if proof
        else (_evidence(signed[-1]) if signed else None),
        proof_failure=stage.proof_failure,
        sign_off_head=head,
        prompt={
            "needs-repro": f"Reproduce repair {repair.subject} and record the failure",
            "ready": f"/deliver repair {repair.subject}",
        }.get(stage.stage),
    )


def _area_context(records: Sequence[Record]) -> tuple[dict[str, str], dict[str, str]]:
    placements = current_placements([r for r in records if r["record_type"] == PLACEMENT])
    areas = {
        r["subject"]: read_area(r).title
        for r in records
        if r["record_type"] == AREA and r["lifecycle_state"] == "active"
    }
    return placements, areas


def _active_repairs(records: Sequence[Record]) -> list[Record]:
    return [
        r for r in records if r["record_type"] == REPAIR_TYPE and r["lifecycle_state"] == "active"
    ]


def load_repairs(project: Project) -> list[RepairGroup]:
    records = catalog_records(project)
    placements, areas = _area_context(records)
    groups = {
        stage: RepairGroup(stage=stage, title=title, repairs=[])
        for stage, title in _STAGE_TITLES.items()
    }
    with prepare_records(records):
        for record in order_by_recorded_at(_active_repairs(records), reverse=True):
            detail = _detail(project, records, read_repair(record), placements, areas)
            groups[detail.stage].repairs.append(detail)
    return list(groups.values())


def load_repair(project: Project, slug: str) -> RepairDetail:
    records = catalog_records(project)
    record = next((r for r in _active_repairs(records) if r["subject"] == slug), None)
    if record is None:
        raise ModelNotFoundError(f"unknown repair {slug!r}")
    placements, areas = _area_context(records)
    with prepare_records(records):
        return _detail(project, records, read_repair(record), placements, areas)


def sign_off_repair(project: Project, slug: str, head: str, signer: str) -> None:
    repair = load_repair(project, slug)
    if not head or repair.sign_off_head != head or repair.phase is None:
        raise ValueError("Sign-off requires the published head of a repair awaiting sign-off.")
    sign_off(project, slug, phase=repair.phase.subject, revision=head, signed_by=signer)
