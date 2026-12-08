"""Pydantic models for every ``/api/*`` response of the dashboard server."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, PlainSerializer, RootModel

from orchestra.conductor.phases.progress.phase_progress import PullRequestState

Timestamp = Annotated[
    datetime,
    PlainSerializer(lambda value: value.isoformat(), return_type=str, when_used="json"),
]


class Model(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ErrorBody(Model):
    error: str


class OkResponse(Model):
    ok: bool


class TokenResponse(Model):
    token: str


class TaskRow(Model):
    id: str
    subject: str
    title: str
    phase: str
    assignee: str
    wave: int | None
    status: str
    waits_on: list[str]
    depends_on: list[str]
    running_since: Timestamp | None
    size: str
    estimate_minutes: int | None
    executor: str
    last_record_at: Timestamp | None
    attempts: int
    retry_budget: int
    write_root: str


class Criterion(Model):
    text: str
    met: bool


class PhaseOutcome(Model):
    landed: str
    deviations: str
    deferred: str
    met_exit_criteria: str


class MilestonePhase(Model):
    subject: str
    title: str
    ordinal: int
    state: str
    outcome: PhaseOutcome | None


class MilestoneRow(Model):
    subject: str
    title: str
    ordinal: int
    state: str
    done: int
    total: int
    id: str
    outcome: str
    exit_criteria: list[Criterion]
    phases: list[MilestonePhase]


class PullRequest(Model):
    number: int
    url: str
    state: PullRequestState
    merged_at: Timestamp | None


class PhaseSummary(Model):
    subject: str
    title: str
    ordinal: int
    state: str
    done: int
    total: int
    id: str
    awaiting_signoff: bool
    sitting: str
    elapsed_minutes: int | None
    unset_estimates: int
    suite: str
    milestone: str
    milestone_title: str
    stage: str
    verified: int | None
    requirements: int | None
    release_ready: bool
    in_progress: list[str]
    pull_request: PullRequest | None = None


class NeedsYouSummary(Model):
    kind: str
    id: str
    subject: str
    text: str
    record_type: str
    task_id: str
    phase: str
    requirement: str
    status: str
    next: str
    result: str
    revision: str


class BacklogSummary(Model):
    id: str
    subject: str
    text: str
    source: str
    phase: str
    status: str
    kind: str
    labels: list[str]
    area: str
    state: str


class IdeaOrigin(Model):
    subject: str
    text: str
    state: str


class EffortSummary(Model):
    effort: str
    goal: str
    position: str
    kind: str
    area: str
    finished: bool
    dormant: bool
    release_ready: bool
    phases: list[PhaseSummary]
    milestones: list[MilestoneRow]
    tasks: list[TaskRow]
    needs_you: list[NeedsYouSummary]
    backlog: list[BacklogSummary]
    origin_ideas: list[IdeaOrigin]


class AreaIdea(Model):
    subject: str
    text: str
    status: str
    area: str
    effort: str
    phase: str
    kind: str
    labels: list[str]
    state: str
    dismissed_reason: str
    replaced_by: str


class AreaView(Model):
    subject: str
    title: str
    scope: str
    open_count: int
    ideas: list[AreaIdea]


class AreasResponse(RootModel[list[AreaView]]):
    pass


class IdeaArea(Model):
    subject: str
    title: str


class OpenIdea(Model):
    id: str
    subject: str
    text: str
    kind: str
    labels: list[str]
    area: str
    effort: str
    backlog_available: bool


class IdeasResponse(Model):
    ideas: list[OpenIdea]
    areas: list[IdeaArea]


class ProductStatement(Model):
    purpose: str
    audience: str


class ProductEntry(Model):
    subject: str
    title: str
    description: str
    status: str


class ProductResponse(Model):
    statement: ProductStatement | None
    capabilities: list[ProductEntry]
    goals: list[ProductEntry]


class ArchitectureDecision(Model):
    title: str
    rationale: str
    status: str


class ArchitectureConstraint(Model):
    name: str
    rule: str
    check: str
    outcome: str
    constraint_id: str
    revision: str


class ArchitectureComponent(Model):
    name: str
    responsibility: str
    interfaces: list[str]
    decisions: list[ArchitectureDecision]
    constraints: list[ArchitectureConstraint]


class ArchitectureArea(Model):
    name: str
    components: list[ArchitectureComponent]


class ArchitectureInterface(Model):
    name: str
    provides: str
    connects: list[str]
    decisions: list[ArchitectureDecision]
    constraints: list[ArchitectureConstraint]


class ArchitectureResponse(Model):
    revision: str
    areas: list[ArchitectureArea]
    interfaces: list[ArchitectureInterface]


class Stage(Model):
    id: str
    state: str


class TaskProgress(Model):
    done: int
    running: int
    remaining: int
    total: int
    wave: int | None
    label: str


class RequirementProgress(Model):
    proven: int
    total: int
    label: str


class RepairProgress(Model):
    used: int
    limit: int
    label: str


class BlockerSummary(Model):
    shown: list[str]
    more: int
    text: str
    items: list[str]


class Progress(Model):
    weight: str
    current: str
    reason: str
    stages: list[Stage]
    tasks: TaskProgress
    requirements: RequirementProgress
    repairs: RepairProgress | None
    blockers: BlockerSummary
    available: bool
    pull_request: PullRequest | None = None


class HubItem(Model):
    kind: str
    effort: str
    subject: str
    title: str
    reason: str
    running: bool
    updated_at: Timestamp | None
    href: str
    step: str
    area: str
    progress: Progress | None = None
    area_title: str
    effort_kind: str


class HubResponse(Model):
    work_next: list[HubItem]
    needs_you: list[HubItem]
    active_phases: list[HubItem]
    generated_at: Timestamp


class SnapshotResponse(Model):
    token: str
    generated_at: str
    store: str
    efforts: list[EffortSummary]


class LinkedTask(Model):
    id: str
    subject: str
    title: str
    status: str


class CheckRun(Model):
    id: str
    result: str
    method: str
    signed_by: str
    revision: str
    recorded_at: Timestamp
    evidence_kind: str


class AcceptanceRow(Model):
    id: str
    subject: str
    criterion: str
    method: str
    verify_command: str
    check: CheckRun | None


class TimelineEvent(Model):
    kind: str
    id: str
    recorded_at: Timestamp
    summary: str
    body: str
    revision: str


class RelatedRecord(Model):
    kind: str
    id: str
    subject: str
    text: str


class AgentAssignment(Model):
    id: str
    subject: str
    recorded_at: Timestamp
    executor: str
    orientation: str
    body: str


class AgentAmendment(Model):
    id: str
    recorded_at: Timestamp
    correction: str


class AgentReport(Model):
    id: str
    recorded_at: Timestamp
    result: str
    verdict: str
    body: str


class AgentWork(Model):
    assignment: AgentAssignment
    amendments: list[AgentAmendment]
    report: AgentReport | None


class TaskDetail(Model):
    id: str
    subject: str
    effort: str
    title: str
    status: str
    phase: str
    wave: int | None
    assignee: str
    body: str
    depends_on: list[LinkedTask]
    blocks: list[LinkedTask]
    acceptances: list[AcceptanceRow]
    timeline: list[TimelineEvent]
    related: list[RelatedRecord]
    running_since: Timestamp | None
    requirements: list[str]
    decisions: list[str]
    size: str
    estimate_minutes: int | None
    executor: str
    agent_work: list[AgentWork]
    write_root: str


class TaskResponse(Model):
    detail: TaskDetail


class DecisionChoice(Model):
    subject: str
    choice: str


class IntegrationView(Model):
    result: str
    conflicts: str


class RequirementRow(Model):
    phase: str
    id: str
    text: str
    status: str
    next: str
    latest_check: CheckRun | None
    tasks: int
    tasks_done: int
    confidence: str
    check_kind: str
    check_at: Timestamp | None


class PhaseEvidence(Model):
    phase: str
    weight: str
    requirements: list[RequirementRow]
    stage: str
    integration: IntegrationView | None
    release_ready: bool
    decisions: list[DecisionChoice]
    non_goals: str
    release_state: str
    stage_reason: str


class ProofView(Model):
    id: str
    kind: str
    revision: str
    base: str
    look: str
    attention: str
    machine: str
    diff: str


class BlueprintRequirement(Model):
    id: str
    text: str
    proof_intent: str
    status: str | None
    work_items: list[str]


class Wave(Model):
    wave: int | None
    work_items: list[str]


class RepairRound(Model):
    round: int
    outcome: str
    base_revision: str
    result_revision: str


class HeadCheck(Model):
    name: str
    run: CheckRun


class PhaseBlueprint(Model):
    requirements: list[BlueprintRequirement]
    non_goals: str
    implementation_plan: str
    artifacts: list[str]
    waves: list[Wave]
    repair_rounds: list[RepairRound]
    checks_revision: str
    checks: list[HeadCheck]
    outcome: PhaseOutcome | None


class PhaseDetail(Model):
    subject: str
    effort: str
    title: str
    state: str
    awaiting_signoff: bool
    body: str
    decisions: list[RelatedRecord]
    constraints: list[RelatedRecord]
    tasks: list[TaskRow]
    evidence: PhaseEvidence | None
    spec_body: str
    design_body: str
    structured: bool
    milestone: str
    milestone_title: str
    proof: ProofView | None
    blueprint: PhaseBlueprint | None


class DecisionEntry(Model):
    subject: str
    phase: str
    choice: str
    alternatives: str
    rationale: str
    counter: str
    superseded: list[DecisionEntry]


class DecisionLog(Model):
    groups: list[tuple[str, list[DecisionEntry]]]


class PhaseResponse(Model):
    detail: PhaseDetail
    tabs: list[str]
    decisions: DecisionLog
    progress: Progress | None = None


class AssessmentView(Model):
    id: str
    status: str
    level: str
    next: str
    confidence: str


class RequirementDetail(Model):
    phase: str
    id: str
    text: str
    status: str
    next: str
    decisions: list[DecisionChoice]
    tasks: list[TaskRow]
    acceptances: list[AcceptanceRow]
    assessments: list[AssessmentView]


class RequirementResponse(Model):
    detail: RequirementDetail


class JournalItem(Model):
    id: str
    record_type: str
    subject: str
    phase: str | None
    recorded_at: Timestamp
    text: str
    open: bool
    task_id: str
    assignee: str
    write_root: str


class JournalResponse(Model):
    open: list[JournalItem]
    rest: list[JournalItem]


class StoredRecord(Model):
    model_config = ConfigDict(from_attributes=True, extra="allow")

    id: str
    record_type: str
    subject: str
    lifecycle_state: str
    revision: str
    recorded_at: str
    body: str
    payload: dict[str, object]
    relationships: dict[str, object]


class RecordResponse(Model):
    record: StoredRecord


class NeedsYouItem(Model):
    kind: str
    id: str
    subject: str
    text: str
    record_type: str
    body: str
    task_id: str
    phase: str
    requirement: str
    status: str
    next: str
    result: str
    revision: str


class NeedsResponse(Model):
    item: NeedsYouItem


class BacklogItem(Model):
    id: str
    subject: str
    effort: str
    text: str
    status: str
    source: str
    phase: str
    body: str
    record_type: str
    kind: str
    labels: list[str]
    area: str
    state: str


class BacklogResponse(Model):
    item: BacklogItem
