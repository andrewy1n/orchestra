"""Phase page detail."""

from __future__ import annotations

from dataclasses import dataclass, field

from dashboard.backend.progress import Progress, build_progress
from orchestra.canon.lifecycle import LIVE_STAGED_STATES, is_inactive
from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.canon.types import Record
from orchestra.conductor.agents.runs import live_phases, phase_runs, stopped_runs
from orchestra.conductor.landing.landing import PROOF_PACKET, proof_packet
from orchestra.conductor.tasks.assignment import ASSIGNMENT
from orchestra.conductor.tasks.task_detail import EXECUTION_REPORT_TYPE
from orchestra.conductor.workspace_types import (
    ASSESSMENT_TYPE,
    INTEGRATION_REPORT_TYPE,
    RELEASE_TYPE,
)
from orchestra.score.facts.detail_facts import (
    ACCEPTANCE_TYPE,
    DECISION_TYPE,
    PHASE_TYPE,
    WORK_ITEM_TYPE,
)
from orchestra.score.facts.workspace_facts import (
    CONSTRAINT_TYPE,
    DESIGN_TYPE,
    MILESTONE_TYPE,
    constraint_facts,
    decision_facts,
)
from orchestra.score.planning.milestone import milestone_facts
from orchestra.score.planning.phase import current_phase_model
from orchestra.score.planning.requirements import (
    SPECIFICATION,
)
from orchestra.score.planning.scope import records_for_phase
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE
from orchestra.views.read.blueprint import PhaseBlueprint, phase_blueprint
from orchestra.views.read.phase import (
    PhaseEvidence,
    phase_evidence,
    phase_rows,
)
from orchestra.views.read.pull_requests import PullRequestListing
from orchestra.views.read.records import (
    list_records,
    newest_record,
    records_by_effort,
)
from orchestra.views.read.snapshot import PhaseOrigin, phase_origins, progress_needs
from orchestra.views.read.stages import load_phase_progress
from orchestra.views.read.store import ModelNotFoundError, catalog_records, current_token
from orchestra.views.read.task import (
    RelatedRecord,
    TaskRow,
    configured_executor_settings,
    task_rows,
)


@dataclass(frozen=True)
class ProofSection:
    title: str
    body: str


@dataclass(frozen=True)
class ProofView:
    id: str
    kind: str
    revision: str
    base: str
    sections: tuple[ProofSection, ...]


@dataclass(frozen=True)
class PhaseDetail:
    subject: str
    effort: str
    title: str
    state: str
    awaiting_signoff: bool
    body: str
    decisions: list[RelatedRecord]
    constraints: list[RelatedRecord]
    tasks: list[TaskRow]
    evidence: PhaseEvidence | None = None
    spec_body: str = ""
    design_body: str = ""
    structured: bool = False
    milestone: str = ""
    milestone_title: str = ""
    proof: ProofView | None = None
    progress: Progress | None = None
    blueprint: PhaseBlueprint | None = None
    origins: list[PhaseOrigin] = field(default_factory=list)


def load_phase_detail(
    target: Project,
    effort: str,
    phase_subject: str,
    pull_requests: PullRequestListing = (),
) -> PhaseDetail:
    """Load one phase with its body, decisions, constraints, and tasks."""

    def by_effort(record_type: str) -> dict[str | None, list[Record]]:
        return records_by_effort(list_records(target, record_type))

    phases = by_effort(PHASE_TYPE)
    snapshot_phases = phases.get(effort, [])
    phase = current_phase_model(phase_subject, snapshot_phases)
    if phase is None:
        current_phase_model(phase_subject, phases.get(None, []))
        raise ModelNotFoundError(f"phase {phase_subject} not found in {effort}")
    record = phase.record
    tasks = records_by_effort(list_records(target, WORK_ITEM_TYPE)).get(effort, [])
    effort_acceptances = by_effort(ACCEPTANCE_TYPE).get(effort, [])
    effort_checks = by_effort(CHECK_RUN_TYPE).get(effort, [])
    decision_records = by_effort(DECISION_TYPE).get(effort, [])
    phase_specs = list_records(target, SPECIFICATION, payload={"phase": phase_subject})
    phase_designs = list_records(target, DESIGN_TYPE, payload={"phase": phase_subject})
    spec = newest_record(records_for_phase(phase_specs, phase_subject, effort))
    design = newest_record(records_for_phase(phase_designs, phase_subject, effort))
    progress_by_phase = load_phase_progress(
        target, current_token(target), pull_requests=pull_requests
    )
    stage_progress = progress_by_phase.get(phase_subject)
    evidence = phase_evidence(
        phase_subject,
        effort,
        phase_specs,
        phase_designs,
        decision_records,
        tasks,
        effort_acceptances,
        effort_checks,
        by_effort(ASSESSMENT_TYPE).get(effort, []),
        by_effort(INTEGRATION_REPORT_TYPE).get(effort, []),
        by_effort(RELEASE_TYPE).get(effort, []),
        snapshot_phases,
        stage_progress,
    )
    settings = configured_executor_settings(target)
    row = next(
        iter(
            phase_rows(
                [record],
                tasks,
                effort_acceptances,
                effort_checks,
                {phase_subject: evidence} if evidence is not None else None,
                settings=settings,
                progress_by_phase=progress_by_phase,
            )
        ),
        None,
    )
    decisions = [
        RelatedRecord("decision", r["id"], r["subject"], decision_facts(r).choice)
        for r in decision_records
        if decision_facts(r).phase == phase_subject and not is_inactive(r["lifecycle_state"])
    ]
    constraints = [
        RelatedRecord("constraint", r["id"], r["subject"], constraint_facts(r).statement)
        for r in by_effort(CONSTRAINT_TYPE).get(effort, [])
        if constraint_facts(r).applies_to == phase_subject and not is_inactive(r["lifecycle_state"])
    ]
    milestone_slug = phase.milestone or ""
    milestone_title = ""
    if milestone_slug:
        milestone_record = next(
            (
                r
                for r in by_effort(MILESTONE_TYPE).get(effort, [])
                if r["subject"] == milestone_slug and r["lifecycle_state"] in LIVE_STAGED_STATES
            ),
            None,
        )
        if milestone_record is not None:
            milestone_title = milestone_facts(milestone_record).title
        else:
            milestone_title = milestone_slug
    packet = proof_packet(list_records(target, PROOF_PACKET), phase)
    proof = None
    if packet is not None:
        proof_body = packet.record.get("body") or ""
        proof = ProofView(
            id=packet.id,
            kind=packet.kind,
            revision=packet.revision,
            base=packet.base or "",
            sections=tuple(
                ProofSection(title, text) for title, text in body_sections(proof_body).items()
            ),
        )
    progress = None
    if row is not None:
        progress = build_progress(
            row,
            task_rows(tasks, settings=settings),
            progress_needs(
                catalog_records(target),
                effort,
                progress_by_phase,
                stopped_runs(
                    {phase_subject: phase_runs(target.project_root, phase_subject)},
                    live_phases(target.project_root),
                ),
            ),
        )
    phase_tasks = [
        t
        for t in task_rows(
            tasks,
            list_records(target, ASSIGNMENT),
            reports=list_records(target, EXECUTION_REPORT_TYPE),
            phases=[record],
            settings=settings,
        )
        if t.phase == phase_subject
    ]
    return PhaseDetail(
        subject=phase_subject,
        effort=effort,
        title=phase.title,
        state=record["lifecycle_state"],
        awaiting_signoff=bool(row and row.awaiting_signoff),
        body=phase.body,
        decisions=decisions,
        constraints=constraints,
        tasks=phase_tasks,
        evidence=evidence,
        spec_body=(spec.get("body") or "") if spec else "",
        design_body=(design.get("body") or "") if design else "",
        structured=spec is not None,
        milestone=milestone_slug,
        milestone_title=milestone_title,
        proof=proof,
        origins=phase_origins(catalog_records(target)).get((effort, phase_subject), []),
        progress=progress,
        blueprint=phase_blueprint(
            target, catalog_records(target), phase, phase_tasks, stage_progress
        ),
    )
