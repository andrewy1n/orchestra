"""Phase page detail: decision log, phase detail, and requirement detail."""

from __future__ import annotations

from dataclasses import dataclass

from dashboard.backend.progress import Progress, build_progress
from orchestra.canon.project import Project
from orchestra.canon.sections import body_section_ci
from orchestra.canon.types import Record
from orchestra.conductor.landing.landing import PROOF_PACKET, proof_packet
from orchestra.conductor.phases.progress.assessment_facts import assessment_facts
from orchestra.conductor.phases.progress.attention import attention_items
from orchestra.conductor.tasks.assignment import ASSIGNMENT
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
from orchestra.score.facts.work_item_facts import (
    record_scope,
    tasks_by_requirement,
    work_item_facts,
)
from orchestra.score.facts.workspace_facts import (
    CONSTRAINT_TYPE,
    DESIGN_TYPE,
    MILESTONE_TYPE,
    constraint_facts,
    decision_facts,
)
from orchestra.score.planning.acceptance import read_acceptance
from orchestra.score.planning.milestone import milestone_facts
from orchestra.score.planning.phase import current_phase_model
from orchestra.score.planning.requirements import (
    SPECIFICATION,
    acceptance_requirement_ids,
)
from orchestra.score.planning.scope import records_for_phase
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE
from orchestra.views.read.blueprint import PhaseBlueprint, phase_blueprint
from orchestra.views.read.phase import (
    LIVE_PHASE_STATES,
    DecisionChoice,
    PhaseEvidence,
    current_phase_models,
    light_specification,
    phase_evidence,
    phase_rows,
    requirement_view,
)
from orchestra.views.read.pull_requests import PullRequestListing
from orchestra.views.read.records import (
    INACTIVE_STATES,
    list_records,
    newest_record,
    recorded_at,
    records_by_effort,
)
from orchestra.views.read.snapshot import phase_landing_facts
from orchestra.views.read.stages import load_phase_progress
from orchestra.views.read.store import ModelError, catalog_records, current_token
from orchestra.views.read.task import (
    AcceptanceRow,
    RelatedRecord,
    TaskRow,
    configured_executor_settings,
    latest_checks,
    task_rows,
)


def _oldest_first(records: list[Record]) -> list[Record]:
    """Order a supersede chain from the original record to the active one.

    Supersede rewrites the predecessor's recorded_at to the moment it is retired,
    which is after the successor's recorded_at was chosen.
    """
    by_id = {record["id"]: record for record in records}
    previous: dict[str, str] = {}
    pointed: set[str] = set()
    for record in records:
        links = [
            ref
            for ref in (record.get("relationships") or {}).get("supersedes") or []
            if ref in by_id
        ]
        if links:
            previous[record["id"]] = links[0]
            pointed.add(links[0])
    ordered: list[Record] = []
    seen: set[str] = set()
    for start in sorted(
        (record for record in records if record["id"] not in pointed), key=recorded_at
    ):
        chain: list[Record] = []
        current: Record | None = start
        while current is not None and current["id"] not in seen:
            seen.add(current["id"])
            chain.append(current)
            current = by_id.get(previous.get(current["id"], ""))
        chain.reverse()
        ordered.extend(chain)
    ordered.extend(
        sorted((record for record in records if record["id"] not in seen), key=recorded_at)
    )
    return ordered


@dataclass(frozen=True)
class AssessmentView:
    id: str
    status: str
    level: str
    next: str
    confidence: str


@dataclass(frozen=True)
class RequirementDetail:
    phase: str
    id: str
    text: str
    status: str
    next: str
    decisions: tuple[DecisionChoice, ...]
    tasks: tuple[TaskRow, ...]
    acceptances: tuple[AcceptanceRow, ...]
    assessments: tuple[AssessmentView, ...]


TABS = ("overview", "spec", "design", "decisions", "evidence", "proof", "tasks")

SIMPLE_TABS = ("overview", "proof", "spec", "decisions", "tasks")


@dataclass(frozen=True)
class ProofView:
    id: str
    kind: str
    revision: str
    base: str
    look: str
    attention: str
    machine: str
    diff: str


@dataclass(frozen=True)
class DecisionEntry:
    subject: str
    phase: str
    choice: str
    alternatives: str
    rationale: str
    counter: str
    superseded: tuple[DecisionEntry, ...] = ()


@dataclass(frozen=True)
class DecisionLog:
    groups: tuple[tuple[str, tuple[DecisionEntry, ...]], ...]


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


def tabs_for(detail: PhaseDetail) -> tuple[str, ...]:
    """Full tab set for a structured phase; simple set otherwise (R1)."""
    base = TABS if detail.structured else SIMPLE_TABS
    if detail.proof is None:
        return tuple(name for name in base if name != "proof")
    return base


def _decision_entry(
    record: Record,
    by_id: dict[str, Record],
    history: bool,
) -> DecisionEntry:
    facts = decision_facts(record)
    body = record.get("body") or ""
    superseded: tuple[DecisionEntry, ...] = ()
    if history:
        kids: list[DecisionEntry] = []
        for ref in (record.get("relationships") or {}).get("supersedes") or []:
            predecessor = by_id.get(ref)
            if predecessor is not None:
                kids.append(_decision_entry(predecessor, by_id, history))
        superseded = tuple(kids)
    return DecisionEntry(
        subject=record["subject"],
        phase=facts.phase,
        choice=facts.choice,
        alternatives=facts.alternatives,
        rationale=body_section_ci(body, "Rationale"),
        counter=body_section_ci(body, "Counter-argument"),
        superseded=superseded,
    )


def load_decision_log(
    target: Project,
    effort: str,
    phase: str | None,
    history: bool,
) -> DecisionLog:
    """Phase- or effort-scoped decisions, with optional superseded chains (R7)."""
    effort_phases = sorted(
        (
            phase
            for phase in current_phase_models(list_records(target, PHASE_TYPE))
            if phase.effort == effort
        ),
        key=lambda phase: (phase.ordinal, phase.subject),
    )
    titles = {phase.subject: phase.title or phase.subject for phase in effort_phases}

    listed = list_records(target, DECISION_TYPE, payload={"effort": effort})
    by_id = {record["id"]: record for record in listed}
    if history:
        for record in list_records(
            target,
            DECISION_TYPE,
            state="superseded",
            payload={"effort": effort},
        ):
            by_id.setdefault(record["id"], record)

    active = [
        record
        for record in by_id.values()
        if record.get("lifecycle_state") not in INACTIVE_STATES
        and _in_effort(record, effort)
        and (phase is None or record_scope(record).phase == phase)
    ]
    active.sort(key=lambda record: (record["subject"], record["id"]))

    grouped: dict[str, list[DecisionEntry]] = {}
    for record in active:
        phase_subject = decision_facts(record).phase
        title = titles.get(phase_subject, phase_subject)
        grouped.setdefault(title, []).append(_decision_entry(record, by_id, history))

    ordered_titles = [
        titles[phase.subject] for phase in effort_phases if titles[phase.subject] in grouped
    ]
    for title in grouped:
        if title not in ordered_titles:
            ordered_titles.append(title)
    return DecisionLog(tuple((title, tuple(grouped[title])) for title in ordered_titles))


def load_phase_detail(
    target: Project,
    effort: str,
    phase_subject: str,
    pull_requests: PullRequestListing = (),
) -> PhaseDetail:
    """Load one phase with its body, decisions, constraints, and tasks."""

    def by_effort(record_type: str) -> dict[str | None, list[Record]]:
        return records_by_effort(list_records(target, record_type))

    snapshot_phases = by_effort(PHASE_TYPE).get(effort, [])
    phase = current_phase_model(phase_subject, snapshot_phases)
    if phase is None:
        raise ModelError(f"phase {phase_subject} not found in {effort}")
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
        if decision_facts(r).phase == phase_subject and r["lifecycle_state"] not in INACTIVE_STATES
    ]
    constraints = [
        RelatedRecord("constraint", r["id"], r["subject"], constraint_facts(r).statement)
        for r in by_effort(CONSTRAINT_TYPE).get(effort, [])
        if constraint_facts(r).applies_to == phase_subject
        and r["lifecycle_state"] not in INACTIVE_STATES
    ]
    milestone_slug = phase.milestone or ""
    milestone_title = ""
    if milestone_slug:
        milestone_record = next(
            (
                r
                for r in by_effort(MILESTONE_TYPE).get(effort, [])
                if r["subject"] == milestone_slug and r["lifecycle_state"] in LIVE_PHASE_STATES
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
            look=body_section_ci(proof_body, "Look"),
            attention=body_section_ci(proof_body, "Attention"),
            machine=body_section_ci(proof_body, "Machine"),
            diff=body_section_ci(proof_body, "Diff"),
        )
    progress = None
    if row is not None:
        progress = build_progress(
            row,
            task_rows(tasks, settings=settings),
            attention_items(
                catalog_records(target),
                effort,
                phase_landing_facts(
                    target.project_root,
                    [(phase.subject, phase.body)] if row.state == "done" else [],
                ),
            ),
        )
    phase_tasks = [
        t
        for t in task_rows(
            tasks,
            list_records(target, ASSIGNMENT),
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
        progress=progress,
        blueprint=phase_blueprint(
            target, catalog_records(target), phase, phase_tasks, stage_progress
        ),
    )


def _assessed(record: Record, phase: str, requirement: str) -> bool:
    facts = assessment_facts(record)
    return facts.phase == phase and facts.requirement == requirement


def _in_effort(record: Record, effort: str) -> bool:
    return record_scope(record).effort in (None, "", effort)


def load_requirement_detail(
    target: Project, effort: str, phase: str, requirement: str
) -> RequirementDetail:
    """Load one requirement, including superseded assessments oldest first."""

    def listed(record_type: str, state: str | None = None) -> list[Record]:
        return list_records(target, record_type, state=state)

    specs = listed(SPECIFICATION)
    by_id = {record["id"]: record for record in listed(ASSESSMENT_TYPE)}
    for record in listed(ASSESSMENT_TYPE, "superseded"):
        by_id.setdefault(record["id"], record)
    history = [
        record
        for record in by_id.values()
        if _assessed(record, phase, requirement) and _in_effort(record, effort)
    ]
    history = _oldest_first(history)
    active = [record for record in history if record.get("lifecycle_state") not in INACTIVE_STATES]
    latest = newest_record(active)
    spec = light_specification(phase, effort, listed(PHASE_TYPE)) or newest_record(
        records_for_phase(specs, phase, effort)
    )
    text_phases = listed(PHASE_TYPE)
    traced = [
        task
        for task in tasks_by_requirement(listed(WORK_ITEM_TYPE), phase).get(requirement, [])
        if _in_effort(task, effort)
    ]
    traced.sort(key=lambda record: record["subject"])
    subjects: list[str] = []
    for task in traced:
        for subject in work_item_facts(task).decisions:
            if subject not in subjects:
                subjects.append(subject)
    acceptances = [
        record
        for record in records_for_phase(listed(ACCEPTANCE_TYPE), phase, effort)
        if requirement in acceptance_requirement_ids(record)
    ]
    acceptances.sort(key=recorded_at)
    check_records = listed(CHECK_RUN_TYPE)
    check_map = latest_checks(check_records)
    shown = requirement_view(
        phase,
        requirement,
        spec=spec,
        phases=text_phases,
        written=latest,
        acceptances=records_for_phase(listed(ACCEPTANCE_TYPE), phase, effort),
        checks=check_records,
        assessments=active,
        decision_subjects=subjects,
        decisions=listed(DECISION_TYPE),
    )
    assignments = listed(ASSIGNMENT)
    return RequirementDetail(
        phase,
        requirement,
        shown.text,
        shown.status,
        shown.next,
        shown.decisions,
        tuple(
            row
            for row in task_rows(
                traced,
                assignments,
                settings=configured_executor_settings(target),
            )
            if row.phase == phase
        ),
        tuple(
            AcceptanceRow(
                acceptance.id,
                acceptance.subject,
                acceptance.criteria or "",
                acceptance.method,
                acceptance.verify_command,
                check_map.get(acceptance.id),
            )
            for acceptance in map(read_acceptance, acceptances)
        ),
        tuple(
            AssessmentView(
                record["id"],
                facts.status,
                facts.level,
                facts.next,
                facts.confidence,
            )
            for record, facts in ((record, assessment_facts(record)) for record in history)
        ),
    )
