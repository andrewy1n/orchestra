"""Phase rows and phase evidence for the shared snapshot."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from orchestra.canon.check_run import read_check_runs
from orchestra.canon.lifecycle import LIVE_STAGED_STATES, is_inactive
from orchestra.canon.sections import body_section_ci
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.phases.progress.assessment_facts import (
    assessment_facts,
    latest_assessments,
)
from orchestra.conductor.phases.progress.phase_progress import PhaseProgress, phase_counts
from orchestra.conductor.phases.progress.release_facts import (
    integration_result,
    is_release_ready,
    release_state,
)
from orchestra.conductor.phases.workflow.signoff import SignoffIndex
from orchestra.conductor.verification.requirements import (
    UNVERIFIED,
    RequirementStatus,
    requirement_status,
)
from orchestra.config.project_config import DEFAULT_EXECUTOR_SETTINGS, ExecutorSettings
from orchestra.score.facts.elapsed import TimedTask, phase_elapsed
from orchestra.score.facts.work_item_facts import (
    decision_choice,
    record_scope,
    tasks_by_requirement,
)
from orchestra.score.lookups import WorkItemOwners, current_phases
from orchestra.score.planning.acceptance import read_acceptance
from orchestra.score.planning.milestone import (
    Criterion,
    PhaseOutcome,
    exit_criteria,
    milestone_facts,
    milestone_goal,
    milestone_state,
    phase_outcome,
)
from orchestra.score.planning.phase import Phase, current_phase_model, read_phase
from orchestra.score.planning.requirements import (
    SPECIFICATION,
    phase_requirements,
)
from orchestra.score.planning.scope import (
    design_decisions,
    records_for_phase,
    spec_requirements,
    spec_weight,
)
from orchestra.views.read.records import live_records, newest_record, recorded_at
from orchestra.views.read.suite_label import suite_labels
from orchestra.views.read.task import CheckRun, check_from, task_rows


@dataclass(frozen=True)
class PhaseRow:
    subject: str
    title: str
    ordinal: int
    state: str
    done: int
    total: int
    id: str = ""
    awaiting_signoff: bool = False
    evidence: PhaseEvidence | None = None
    sitting: str = ""
    body: str = ""
    elapsed_minutes: int | None = None
    unset_estimates: int = 0
    suite: str = ""
    milestone: str = ""
    milestone_title: str = ""
    in_progress: tuple[str, ...] = ()
    updated_at: datetime | None = None
    progress: PhaseProgress | None = None


@dataclass(frozen=True)
class MilestonePhase:
    subject: str
    title: str
    ordinal: int
    state: str
    outcome: PhaseOutcome | None


@dataclass(frozen=True)
class PhaseOrigin:
    kind: Literal["repair", "idea"]
    title: str
    href: str | None


@dataclass(frozen=True)
class MilestoneRow:
    subject: str
    title: str
    ordinal: int
    state: str
    done: int
    total: int
    id: str = ""
    goal: str = ""
    exit_criteria: tuple[Criterion, ...] = ()
    phases: tuple[MilestonePhase, ...] = ()
    origins: tuple[PhaseOrigin, ...] = ()


@dataclass(frozen=True)
class MilestoneDeliveryPhase:
    subject: str
    title: str
    ordinal: int
    state: str


@dataclass(frozen=True)
class MilestoneDelivery:
    slug: str
    title: str
    effort: str
    state: Literal["running", "stopped"]
    detail: str
    phases: tuple[MilestoneDeliveryPhase, ...]


@dataclass(frozen=True)
class PlannedMilestonePhase:
    subject: str
    title: str
    ordinal: int
    state: str
    plan_ready: bool


@dataclass(frozen=True)
class PlannedMilestone:
    slug: str
    title: str
    effort: str
    goal: str
    updated_at: datetime
    phases: tuple[PlannedMilestonePhase, ...]


def _texts_for(phases: list[Record], spec: Record | None, phase: str) -> dict[str, str]:
    return dict(phase_requirements([*phases, *([spec] if spec is not None else [])], phase))


def current_phase_models(records: list[Record]) -> list[Phase]:
    return [read_phase(record) for record in current_phases(records).values()]


def light_specification(phase: str, effort: str, phases: list[Record]) -> Record | None:
    current = current_phase_model(phase, phases)
    if current is None or current.weight != "light":
        return None
    record = current.record
    body = current.body
    payload: JsonObject = {
        "phase": phase,
        "effort": effort,
        "weight": "light",
        "requirements": [rid for rid, _ in phase_requirements(phases, phase)],
    }
    return {
        "id": record["id"],
        "record_type": SPECIFICATION,
        "subject": record["subject"],
        "payload": payload,
        "lifecycle_state": "active",
        "relationships": record["relationships"],
        "revision": record["revision"],
        "recorded_at": record["recorded_at"],
        "body": body,
    }


def _choice_text(record: Record) -> str:
    choice = decision_choice(record)
    return choice if isinstance(choice, str) else ""


def _choices(subjects: list[str], decisions: list[Record]) -> tuple[DecisionChoice, ...]:
    by_subject: dict[str, Record] = {}
    for record in sorted(live_records(decisions), key=recorded_at):
        by_subject[record["subject"]] = record
    return tuple(
        DecisionChoice(
            subject,
            _choice_text(by_subject[subject]) if subject in by_subject else "",
        )
        for subject in subjects
    )


def evidence_records_by_phase(
    acceptances: list[Record], checks: list[Record]
) -> tuple[dict[str | None, list[Record]], dict[str | None, list[Record]]]:
    by_phase: dict[str | None, list[Record]] = {}
    acceptance_phases: dict[str, str | None] = {}
    for record in acceptances:
        phase = record_scope(record).phase
        by_phase.setdefault(phase, []).append(record)
        acceptance_phases[record["id"]] = phase
    phase_checks: dict[str | None, list[Record]] = {}
    for run in read_check_runs(checks):
        if run.criterion_id not in acceptance_phases:
            continue
        phase = acceptance_phases[run.criterion_id]
        phase_checks.setdefault(phase, []).append(run.record)
    return by_phase, phase_checks


def sitting_phrase(body: str) -> str:
    """Return the phase sitting phrase from the first Size: line, or empty."""
    for line in (body or "").splitlines():
        if "Size:" not in line:
            continue
        text = line.split("Size:", 1)[1]
        if "more than one" in text:
            return "more than one"
        if "one sitting" in text:
            return "one sitting"
        return ""
    return ""


def phase_rows(
    records: list[Record],
    tasks: list[Record],
    acceptances: list[Record] | None = None,
    checks: list[Record] | None = None,
    evidence_by_phase: dict[str, PhaseEvidence] | None = None,
    *,
    settings: ExecutorSettings = DEFAULT_EXECUTOR_SETTINGS,
    progress_by_phase: dict[str, PhaseProgress] | None = None,
    signoff_owners: WorkItemOwners | None = None,
) -> list[PhaseRow]:
    evidence_by_phase = evidence_by_phase or {}
    suite_runs = suite_labels(checks or [])
    signoff = SignoffIndex(signoff_owners or tasks, acceptances or [], checks or [])
    by_phase: dict[str | None, list[Record]] = {}
    for task in tasks:
        if task["lifecycle_state"] in LIVE_STAGED_STATES:
            by_phase.setdefault(record_scope(task).phase, []).append(task)
    rows: list[PhaseRow] = []
    for phase in current_phase_models(records):
        record = phase.record
        if record["lifecycle_state"] not in LIVE_STAGED_STATES:
            continue
        members = by_phase.get(phase.subject, [])
        awaiting = signoff.awaiting(record["lifecycle_state"], members)
        elapsed = phase_elapsed(
            [
                TimedTask(row.id, row.wave, row.estimate_minutes, row.executor)
                for row in task_rows(members, settings=settings)
            ]
        )
        progress = phase_counts(members, phase.subject)
        body = phase.body
        rows.append(
            PhaseRow(
                subject=phase.subject,
                title=phase.title,
                ordinal=phase.ordinal,
                state=record["lifecycle_state"],
                done=progress.done,
                total=progress.total,
                id=phase.id,
                awaiting_signoff=awaiting,
                evidence=evidence_by_phase.get(phase.subject),
                sitting=sitting_phrase(body),
                body=body,
                elapsed_minutes=elapsed.minutes,
                unset_estimates=elapsed.unset_estimates,
                suite=suite_runs.label(phase.subject),
                milestone=phase.milestone or "",
                in_progress=progress.in_progress,
                progress=progress_by_phase.get(phase.subject)
                if progress_by_phase is not None
                else None,
            )
        )
    rows.sort(key=lambda row: (row.ordinal, row.subject))
    return rows


def milestone_rows(records: list[Record], phases: list[PhaseRow]) -> list[MilestoneRow]:
    by_slug: dict[str, list[PhaseRow]] = {}
    for phase in phases:
        if phase.milestone:
            by_slug.setdefault(phase.milestone, []).append(phase)
    rows: list[MilestoneRow] = []
    for record in records:
        if record["lifecycle_state"] not in LIVE_STAGED_STATES:
            continue
        facts = milestone_facts(record)
        members = by_slug.get(facts.subject, [])
        body = record.get("body") or ""
        rows.append(
            MilestoneRow(
                subject=facts.subject,
                title=facts.title,
                ordinal=facts.ordinal,
                state=milestone_state([phase.state for phase in members]),
                done=sum(phase.state == "done" for phase in members),
                total=len(members),
                id=facts.id,
                goal=milestone_goal(body),
                exit_criteria=exit_criteria(body, (phase.body for phase in members)),
                phases=tuple(
                    MilestonePhase(
                        phase.subject,
                        phase.title,
                        phase.ordinal,
                        phase.state,
                        phase_outcome(phase.body),
                    )
                    for phase in members
                ),
            )
        )
    rows.sort(key=lambda row: (row.ordinal, row.subject))
    return rows


def attach_milestones(phases: list[PhaseRow], milestones: list[MilestoneRow]) -> list[PhaseRow]:
    """Copy milestone titles onto phases and sort ungrouped first, then by milestone ordinal."""
    from dataclasses import replace

    titles = {row.subject: row.title for row in milestones}
    ordinals = {row.subject: row.ordinal for row in milestones}
    attached = [
        replace(
            phase,
            milestone_title=titles.get(phase.milestone, "") if phase.milestone else "",
        )
        for phase in phases
    ]

    def sort_key(phase: PhaseRow) -> tuple[int, int, int, str]:
        if not phase.milestone:
            return (0, 0, phase.ordinal, phase.subject)
        return (1, ordinals.get(phase.milestone, 10**6), phase.ordinal, phase.subject)

    attached.sort(key=sort_key)
    return attached


@dataclass(frozen=True)
class DecisionChoice:
    subject: str
    choice: str


@dataclass(frozen=True)
class IntegrationView:
    result: str
    conflicts: str


@dataclass(frozen=True)
class RequirementRow:
    phase: str
    id: str
    text: str
    status: str
    next: str
    latest_check: CheckRun | None
    tasks: int
    tasks_done: int = 0
    confidence: str = ""
    check_kind: str = ""
    check_at: datetime | None = None


@dataclass(frozen=True)
class PhaseEvidence:
    phase: str
    weight: str
    requirements: tuple[RequirementRow, ...]
    stage: str
    integration: IntegrationView | None
    release_ready: bool
    decisions: tuple[DecisionChoice, ...]
    non_goals: str
    release_state: str = ""
    stage_reason: str = ""


def _assessment_view(
    written: Record | None, derived: RequirementStatus | None
) -> tuple[str, str, str]:
    status = derived.status if derived is not None else UNVERIFIED
    if written is None:
        return status, "", ""
    facts = assessment_facts(written)
    nxt = facts.next if derived is not None and derived.assessment_id else ""
    return status, nxt, facts.confidence


def _live_pool(*groups: list[Record]) -> list[Record]:
    return [record for group in groups for record in live_records(group)]


@dataclass(frozen=True)
class RequirementView:
    text: str
    status: str
    next: str
    decisions: tuple[DecisionChoice, ...]


def requirement_view(
    phase: str,
    requirement: str,
    *,
    spec: Record | None,
    phases: list[Record],
    written: Record | None,
    acceptances: list[Record],
    checks: list[Record],
    assessments: list[Record],
    decision_subjects: list[str],
    decisions: list[Record],
) -> RequirementView:
    """Status, next step, text, and decisions for one requirement."""
    pool = _live_pool([spec] if spec is not None else [], acceptances, checks, assessments)
    status, nxt, _ = _assessment_view(written, requirement_status(pool, phase).get(requirement))
    return RequirementView(
        _texts_for(phases, spec, phase).get(requirement, ""),
        status,
        nxt,
        _choices(decision_subjects, decisions),
    )


def phase_evidence(
    phase: str,
    effort: str,
    specs: list[Record],
    designs: list[Record],
    decisions: list[Record],
    tasks: list[Record],
    acceptances: list[Record],
    checks: list[Record],
    assessments: list[Record],
    reports: list[Record],
    releases: list[Record],
    phases: list[Record] | None = None,
    progress: PhaseProgress | None = None,
) -> PhaseEvidence | None:
    spec = light_specification(phase, effort, phases or []) or newest_record(
        records_for_phase(specs, phase, effort)
    )
    if spec is None:
        return None
    spec_ids = spec_requirements(spec)
    texts = _texts_for(phases or [], spec, phase)
    latest = latest_assessments(assessments, phase)
    acceptances_by_phase, checks_by_phase = evidence_records_by_phase(acceptances, checks)
    acceptances = acceptances_by_phase.get(phase, [])
    checks = checks_by_phase.get(phase, [])
    live_acceptances = [
        record
        for record in acceptances
        if not is_inactive(record.get("lifecycle_state")) and record_scope(record).phase == phase
    ]
    acceptance_ids = {record["id"] for record in live_acceptances}
    requirements_by_acceptance = {
        record["id"]: set(listed)
        for record in live_acceptances
        if (listed := read_acceptance(record).listed_requirements) is not None
    }
    checks_by_criterion: dict[str, list[Record]] = {}
    checks_by_requirement: dict[str, list[Record]] = {}
    for facts in read_check_runs(checks):
        record = facts.record
        if is_inactive(record.get("lifecycle_state")):
            continue
        if facts.criterion_id not in acceptance_ids:
            continue
        checks_by_criterion.setdefault(facts.criterion_id, []).append(record)
        if facts.requirement:
            checks_by_requirement.setdefault(facts.requirement, []).append(record)
    traced_tasks = tasks_by_requirement(tasks, phase)
    pool = _live_pool([spec], acceptances, checks, assessments)
    derived = requirement_status(pool, phase)
    rows: list[RequirementRow] = []
    for requirement in spec_ids:
        status, nxt, confidence = _assessment_view(
            latest.get(requirement), derived.get(requirement)
        )
        traced = traced_tasks.get(requirement, [])
        matched: list[Record] = []
        for acceptance_id, names in requirements_by_acceptance.items():
            if requirement in names:
                matched.extend(checks_by_criterion.get(acceptance_id, ()))
        matched.extend(checks_by_requirement.get(requirement, ()))
        chosen = newest_record(matched)
        check = check_from(chosen) if chosen else None
        rows.append(
            RequirementRow(
                phase,
                requirement,
                texts.get(requirement, ""),
                status,
                nxt,
                check,
                len(traced),
                tasks_done=sum(1 for task in traced if task.get("lifecycle_state") == "done"),
                confidence=confidence,
                check_kind=check.evidence_kind if check else "",
                check_at=check.recorded_at if check else None,
            )
        )
    design = newest_record(records_for_phase(designs, phase, effort))
    subjects = list(design_decisions(design)) if design else []
    report = newest_record(records_for_phase(reports, phase, effort))
    integration = None
    if report is not None:
        integration = IntegrationView(
            integration_result(report),
            body_section_ci(report.get("body") or "", "Conflicts"),
        )
    latest_release = newest_record(records_for_phase(releases, phase, effort))
    release_ready = is_release_ready(latest_release, derived)
    release_state_text = release_state(latest_release) if latest_release else ""
    return PhaseEvidence(
        phase,
        spec_weight(spec),
        tuple(rows),
        (progress.current or "") if progress is not None else "",
        integration,
        release_ready,
        _choices(subjects, decisions),
        body_section_ci(spec.get("body") or "", "Non-goals"),
        release_state=release_state_text,
        stage_reason=progress.reason if progress is not None else "",
    )
