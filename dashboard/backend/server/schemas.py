"""Pydantic models for every ``/api/*`` response of the dashboard server."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PlainSerializer, RootModel

from dashboard.backend.shipped import ChangeKind, ListingState
from orchestra.composer.records import IdeaStage
from orchestra.conductor.agents.runs import RunOutcome
from orchestra.conductor.agents.types import ErrorKind
from orchestra.conductor.landing.merge_decision import DecisionKind, ReasonKind
from orchestra.conductor.landing.merge_evidence import CheckState
from orchestra.conductor.phases.progress.attention import NeedKind
from orchestra.conductor.phases.progress.phase_progress import PullRequestState
from orchestra.conductor.phases.progress.repair_state import Stage as RepairStage
from orchestra.views.read.artifacts import CompareMode, LineKind
from orchestra.views.read.runs import RunPhaseState

Timestamp = Annotated[
    datetime,
    PlainSerializer(lambda value: value.isoformat(), return_type=str, when_used="json"),
]


class Model(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ErrorBody(Model):
    error: str


class ProjectRow(Model):
    id: str | None
    name: str
    root: str
    launch: bool
    error: str


class ProjectsResponse(RootModel[list[ProjectRow]]):
    pass


ArtifactFormat = Literal[
    "markdown", "html", "mermaid", "json", "text", "svg", "png", "jpeg", "webp"
]


class ArtifactRevisionSummary(Model):
    id: str
    title: str
    format: ArtifactFormat
    digest: str
    byte_count: int
    recorded_at: str


class ArtifactPinningBlueprint(Model):
    phase: str
    effort: str
    revisions: list[str]


class ArtifactLibraryEntry(Model):
    subject: str
    latest: ArtifactRevisionSummary
    revision_count: int
    ideas: list[str]
    efforts: list[str]
    phases: list[str]
    pinned_by: list[ArtifactPinningBlueprint]


class ArtifactLibraryResponse(RootModel[list[ArtifactLibraryEntry]]):
    pass


class ArtifactHistoryRevision(Model):
    ordinal: int
    summary: ArtifactRevisionSummary
    ideas: list[str]
    efforts: list[str]
    phases: list[str]
    latest: bool
    content_changed: bool
    pinned_by: list[ArtifactPinningBlueprint]


class ArtifactHistoryResponse(RootModel[list[ArtifactHistoryRevision]]):
    pass


class ArtifactDiffLine(Model):
    kind: LineKind
    text: str


class ArtifactHunk(Model):
    base_start: int
    base_count: int
    head_start: int
    head_count: int
    lines: list[ArtifactDiffLine]


class ArtifactCompareResponse(Model):
    subject: str
    base: ArtifactRevisionSummary
    head: ArtifactRevisionSummary
    mode: CompareMode
    identical: bool
    added: int
    removed: int
    hunks: list[ArtifactHunk]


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
    profile: str
    needs: list[str]
    touches: list[str]
    requirements: list[str]
    runner: str
    model: str
    tokens_total: int | None
    cost_usd: float | None
    job_duration_s: float | None
    pool: list[str]
    policy: str
    dropped: list[str]
    tier_moves: list[str]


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
    goal: str
    exit_criteria: list[Criterion]
    phases: list[MilestonePhase]
    origins: list[PhaseOrigin] = Field(default_factory=list)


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


class PhaseOrigin(Model):
    kind: Literal["repair", "idea"]
    title: str
    href: str | None


class NeedsYouItem(Model):
    kind: NeedKind
    id: str
    effort: str
    phase: str
    title: str
    text: str
    prompt: str
    href: str
    updated_at: Timestamp | None
    details: list[str] | None = None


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
    kind: str
    area: str
    finished: bool
    dormant: bool
    release_ready: bool
    phases: list[PhaseSummary]
    milestones: list[MilestoneRow]
    tasks: list[TaskRow]
    needs_you: list[NeedsYouItem]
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
    icon: str
    open_count: int
    ideas: list[AreaIdea]


class AreasResponse(RootModel[list[AreaView]]):
    pass


class IdeaArea(Model):
    subject: str
    title: str


class IdeaWork(Model):
    kind: Literal["phase", "milestone"]
    subject: str
    title: str
    state: str
    href: str | None


class IdeaRow(Model):
    id: str
    subject: str
    title: str
    stage: IdeaStage
    area: str
    area_title: str
    recorded_at: str
    line: str
    work: IdeaWork | None


class IdeaGroup(Model):
    stage: IdeaStage
    title: str
    open: bool
    ideas: list[IdeaRow]


class IdeasResponse(Model):
    groups: list[IdeaGroup]
    areas: list[IdeaArea]


class IdeaResearch(Model):
    revision: str
    subject: str
    title: str
    ordinal: int
    newest_revision: str
    newest_ordinal: int
    href: str
    compare_href: str | None


class IdeaPrompts(Model):
    promote_phase: str | None
    promote_milestone: str | None
    research: str | None


class IdeaDetail(Model):
    id: str
    subject: str
    title: str
    stage: IdeaStage
    stage_title: str
    action: Literal["promote", "research", "finish"] | None
    area: str
    area_title: str
    labels: list[str]
    recorded_at: str
    problem: str
    success: str
    question: str
    answer: str
    missing: list[str]
    line: str
    research: list[IdeaResearch]
    work: IdeaWork | None
    prompts: IdeaPrompts
    dismiss_reasons: list[str]
    replacement_reasons: list[str]
    can_dismiss: bool
    can_edit: bool
    revision: str
    question_locked: bool
    areas: list[IdeaArea]


class IdeaDismissRequest(Model):
    reason: str
    replaced_by: str | None = None


class IdeaCreateRequest(Model):
    title: str
    area: str | None = None
    problem: str | None = None
    success: str | None = None
    question: str | None = None


class IdeaEditRequest(Model):
    title: str
    area: str = ""
    problem: str = ""
    success: str = ""
    question: str = ""
    revision: str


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


class PreviewRequirement(Model):
    id: str
    text: str
    met: bool


class PreviewTask(Model):
    subject: str
    title: str
    status: str
    wave: int | None
    model: str
    attempts: int
    running_since: Timestamp | None


class PhasePreview(Model):
    goal: str
    phases_done: int
    phases_total: int
    problem: str
    requirements: list[PreviewRequirement]
    tasks: list[PreviewTask]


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
    preview: PhasePreview
    area_title: str
    effort_kind: str
    origins: list[PhaseOrigin] = Field(default_factory=list)


class MilestoneDeliveryPhase(Model):
    subject: str
    title: str
    ordinal: int
    state: str


class MilestoneDelivery(Model):
    slug: str
    title: str
    effort: str
    state: Literal["running", "stopped"]
    detail: str
    phases: list[MilestoneDeliveryPhase]


class PlannedMilestonePhase(Model):
    subject: str
    title: str
    ordinal: int
    state: str
    plan_ready: bool


class PlannedMilestone(Model):
    slug: str
    title: str
    effort: str
    goal: str
    updated_at: Timestamp
    phases: list[PlannedMilestonePhase]


class HubResponse(Model):
    work_next: list[NeedsYouItem]
    needs_you: list[NeedsYouItem]
    active_phases: list[HubItem]
    milestone_deliveries: list[MilestoneDelivery]
    planned_milestones: list[PlannedMilestone]
    generated_at: Timestamp
    sync_error: str = ""


class SnapshotResponse(Model):
    token: str
    generated_at: str
    store: str
    sync_error: str = ""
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
    runner: str
    model: str
    tokens_total: int | None
    cost_usd: float | None
    job_duration_s: float | None
    pool: list[str]
    policy: str
    dropped: list[str]
    tier_moves: list[str]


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
    profile: str
    needs: list[str]
    touches: list[str]
    runner: str
    model: str
    tokens_total: int | None
    cost_usd: float | None
    job_duration_s: float | None
    pool: list[str]
    policy: str
    dropped: list[str]
    tier_moves: list[str]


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


class ProofSection(Model):
    title: str
    body: str


class ProofView(Model):
    id: str
    kind: str
    revision: str
    base: str
    sections: list[ProofSection]


class BlueprintRequirement(Model):
    id: str
    text: str
    proof_intent: str
    status: str | None
    work_items: list[str]


class Wave(Model):
    wave: int | None
    work_items: list[str]


class HeadCheck(Model):
    name: str
    run: CheckRun


class RepairRound(Model):
    round: int
    outcome: str
    base_revision: str
    result_revision: str
    lanes: list[str]
    duration_s: float | None
    before: list[HeadCheck]
    after: list[HeadCheck]


class BlueprintArtifactPin(Model):
    revision: str
    subject: str
    title: str
    format: ArtifactFormat
    latest_revision: str
    latest_ordinal: int


class PhaseBlueprint(Model):
    requirements: list[BlueprintRequirement]
    non_goals: str
    diagrams: list[str]
    implementation_plan: str
    artifacts: list[str]
    artifact_pins: list[BlueprintArtifactPin]
    waves: list[Wave]
    repair_rounds: list[RepairRound]
    checks_revision: str | None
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
    origins: list[PhaseOrigin] = Field(default_factory=list)


class PhaseResponse(Model):
    detail: PhaseDetail
    progress: Progress | None = None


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


class RunFlags(Model):
    prefer: list[str]
    exclude: list[str]
    runner: str | None


class RunState(Model):
    pid: int
    phase: str
    status: str
    stage: str
    started_at: str
    updated_at: str
    flags: RunFlags
    waiting_until: str | None
    waiting_reason: str | None
    blocker: str | None


class DeliverEvent(Model):
    at: str
    group: str
    scope: str
    kind: str
    summary: str
    issue: str | None
    stats: dict[str, object]
    fields: dict[str, object]
    excerpt: str | None


class EventCount(Model):
    kind: str
    count: int


class EventGroup(Model):
    group: str
    step: str
    events: list[DeliverEvent]
    counts: list[EventCount]
    cost_usd: float
    tokens_total: int


class TaskAttempt(Model):
    task: str
    role: str
    runner: str
    status: str
    error_kind: str
    at: str | None
    duration_s: float | None
    tokens_total: int | None
    cost_usd: float | None
    model: str
    pool: list[str]
    policy: str
    dropped: list[str]
    tier_moves: list[str]
    prompt_file: str | None
    transcript_file: str | None
    running: bool
    job_id: str | None
    members: list[str]


class DeliverTotals(Model):
    cost_usd: float
    tokens_total: int
    verify_rounds: int
    elapsed_s: float
    wait_s: float


class TierPool(Model):
    tier: str
    policy: str
    runners: list[str]


class RunnerStatus(Model):
    name: str
    model: str
    state: str
    phase: str | None
    role: str | None
    task: str | None
    fault_streak: int
    cooldown_end: float | None
    quota_used: int
    quota_max: int | None
    quota_reset: float | None


class RunnersResponse(Model):
    tiers: list[TierPool]
    runners: list[RunnerStatus]


class RunJob(Model):
    role: str
    name: str
    runner: str
    model: str
    started_at: Timestamp
    duration_s: float | None
    tokens_total: int | None
    error_kind: ErrorKind


class RunRow(Model):
    phase: str
    run_id: str
    started_at: Timestamp
    ended_at: Timestamp | None
    outcome: RunOutcome
    cause: str
    detail: str
    tasks_merged: int
    jobs: list[RunJob]
    next_run_at: Timestamp | None


class RunPhase(Model):
    subject: str
    title: str
    effort: str
    state: RunPhaseState
    stage: str
    prompt: str
    merged_at: Timestamp | None
    runs: int
    stops_in_a_row: int
    ended_runs_s: float
    tokens_total: int
    tasks_done: int
    tasks_total: int


class RunsResponse(Model):
    since: Timestamp
    older: int
    phases: list[RunPhase]
    runs: list[RunRow]


class ShippedPhase(Model):
    subject: str
    title: str
    effort: str
    tasks_done: int
    requirements_proven: int
    requirements_total: int


class ShippedChange(Model):
    number: int
    url: str
    title: str
    kind: ChangeKind
    scope: str
    merged_at: Timestamp
    additions: int
    deletions: int
    phase: ShippedPhase | None


class ShippedResponse(Model):
    state: ListingState
    changes: list[ShippedChange]


class DeliverResponse(Model):
    phase: str
    run: RunState | None
    event_groups: list[EventGroup]
    task_attempts: list[TaskAttempt]
    totals: DeliverTotals


class StepCheck(Model):
    name: str
    status: str
    started_at: float | None
    seconds: float | None
    queued_s: float
    usual_s: float | None
    reason: str
    output: str


class StoryStep(Model):
    id: str
    role: str
    title: str
    started_at: float
    seconds: float | None
    result: Literal["running", "finished", "passed", "needs_work", "failed", "interrupted"]
    model: str
    summary: str
    transcript_file: str | None
    tokens_total: int | None
    cost_usd: float | None
    policy: str
    pool: list[str]
    check_run: str | None
    checks: list[StepCheck]


class StoryMark(Model):
    at: float
    kind: Literal["merge", "blocked", "fault", "refused", "wait"]
    text: str
    detail: str


class StoryResponse(Model):
    phase: str
    running: bool
    stage: str
    waiting_reason: str | None
    waiting_until: str | None
    cost_usd: float | None
    steps: list[StoryStep]
    marks: list[StoryMark]


ConversationVerb = Literal["Run", "Read", "Search", "Edit", "Delete", "Use"]


class Doing(Model):
    verb: ConversationVerb | None
    text: str
    since: float | None


class LiveStep(Model):
    id: str
    title: str
    model: str
    started_at: float
    checks_done: int
    checks_total: int
    doing: Doing | None


class LiveRun(Model):
    phase: str
    stage: str
    started_at: float
    waiting_reason: str | None
    waiting_until: str | None
    steps: list[LiveStep]


class LiveResponse(Model):
    runs: list[LiveRun]


class VerdictFinding(Model):
    kind: str
    severity: str
    blocking: bool
    observed: str
    expected: str
    consequence: str
    locations: list[str]


class VerdictNote(Model):
    label: str
    text: str


class Verdict(Model):
    passed: bool
    findings: list[VerdictFinding]
    notes: list[VerdictNote]


class ConversationEntry(Model):
    id: str
    kind: Literal["say", "tool", "error", "raw"]
    at: float | None
    text: str
    verb: ConversationVerb | None
    running: bool
    ended_at: float | None
    output: str
    failed: bool
    exit_code: int | None
    added: int
    removed: int
    verdict: Verdict | None


class ToolEnd(Model):
    id: str
    ended_at: float | None
    output: str
    failed: bool
    exit_code: int | None
    added: int
    removed: int


class ConversationResponse(Model):
    entries: list[ConversationEntry]
    ends: list[ToolEnd]
    offset: int


class CheckOutputResponse(Model):
    text: str
    truncated: bool


class PhaseMergeRequest(Model):
    effort: str = Field(min_length=1)
    phase: str = Field(min_length=1)
    head: str = Field(pattern=r"^(?:[a-f0-9]{40}|[a-f0-9]{64})$")
    action: Literal["merge", "cancel"]


class PhaseMergeResponse(Model):
    ok: Literal[True]


class ReviewPullRequest(Model):
    number: int
    title: str
    url: str
    state: Literal["OPEN", "CLOSED", "MERGED"]
    is_draft: bool
    head_sha: str
    created_at: Timestamp
    updated_at: Timestamp
    merged_at: Timestamp | None
    closed_at: Timestamp | None
    merge_commit: str | None


DiffGroupName = Literal["tests", "docs", "styles", "components", "code", "other"]


class ReviewDiffGroup(Model):
    group: DiffGroupName
    files: int = 0
    additions: int = 0
    deletions: int = 0


class ReviewCheck(Model):
    name: str
    source: str
    state: CheckState
    url: str
    duration_seconds: float | None
    started_at: Timestamp | None
    completed_at: Timestamp | None


class ReviewFinding(Model):
    task: str
    kind: str
    severity: str
    expected: str
    observed: str
    blocking: bool = False
    requirement: str = ""
    trigger: str = ""
    consequence: str = ""
    escape: str = ""
    locations: list[str] = Field(default_factory=list)
    follow_up: str = ""


class ReviewVerdict(Model):
    verdict: Literal["PASS", "NEEDS_WORK"]
    head: str
    findings: list[ReviewFinding]


class ReviewImagePair(Model):
    before: str | None
    after: str


class ReviewScreen(Model):
    name: str
    state: Literal["new", "changed", "unchanged"]
    images: dict[str, ReviewImagePair]


class ReviewChapter(Model):
    screen: str
    start: float


class ReviewMedia(Model):
    revision: str
    video: str | None = None
    files: list[str]
    chapters: list[ReviewChapter] = Field(default_factory=list)
    screens: list[ReviewScreen]


class ReviewMergeReason(Model):
    kind: ReasonKind
    detail: str


class ReviewMergeDecision(Model):
    head: str
    decision: DecisionKind
    reasons: tuple[ReviewMergeReason, ...]
    pending_ci: bool
    mergeability_checked: bool


class ReviewAttentionItem(Model):
    tag: str
    tone: Literal["warn", "bad"]
    summary: str
    details: list[str] = Field(default_factory=list)


class ReviewChangeArea(Model):
    name: str
    summary: str
    files: list[str] = Field(default_factory=list)


class ReviewAuditReceipt(Model):
    name: str
    dimension: str
    status: str
    record_id: str


class ReviewAudit(Model):
    passed: int
    total: int
    head: str
    base: str
    review_verdict: str | None = None
    receipts: list[ReviewAuditReceipt] = Field(default_factory=list)


class ReviewDemoScenario(Model):
    id: str
    title: str
    short: str
    trigger: str
    summary_before: str
    summary_after: str
    changed: bool
    kind: Literal["http", "text", "diff", "html"]
    before: str
    after: str
    files: list[str] = Field(default_factory=list)


class ReviewDemoManifest(Model):
    revision: str
    base: str
    digest: str
    probe: str
    scenarios: list[ReviewDemoScenario] = Field(default_factory=list)


class ReviewTourImage(Model):
    name: str
    width: int
    before: str | None = None
    after: str


class ReviewTourScenario(Model):
    id: str
    sentence: str
    new: bool
    result: Literal["passed", "failed"]
    error: str | None = None
    screenshot: str | None = None
    clip: str
    images: list[ReviewTourImage] = Field(default_factory=list)
    before_error: str | None = None


class ReviewTourManifest(Model):
    revision: str
    base: str
    digest: str
    script: str
    scenarios: list[ReviewTourScenario] = Field(default_factory=list)


class PhaseReviewResponse(Model):
    github_state: Literal["no-pull-request", "loading", "available", "unavailable"]
    github_error: str | None = None
    pull_request: ReviewPullRequest | None = None
    diff: list[ReviewDiffGroup] = Field(default_factory=list)
    checks: list[ReviewCheck] = Field(default_factory=list)
    review_state: Literal["no-review", "available", "unavailable"]
    review: ReviewVerdict | None = None
    media_state: Literal["no-ui-change", "available", "unavailable"]
    media: ReviewMedia | None = None
    merge_decision: ReviewMergeDecision | None = None
    request_state: Literal["none", "requested", "stale", "unknown"]
    requested_head: str | None = None
    merge_action: Literal["merge", "cancel"] | None = None
    attention: list[ReviewAttentionItem] = Field(default_factory=list)
    change_map: list[ReviewChangeArea] = Field(default_factory=list)
    audit: ReviewAudit | None = None
    demo_state: Literal["no-demo", "available", "unavailable"] = "no-demo"
    demos: ReviewDemoManifest | None = None
    tour_state: Literal["no-tour", "available", "unavailable"] = "no-tour"
    tour: ReviewTourManifest | None = None


class RepairEvidence(Model):
    revision: str
    result: str
    output: str
    command: str | None = None
    signed_by: str | None = None


class RepairPhase(Model):
    subject: str
    title: str
    state: str
    href: str


class RepairDetail(Model):
    slug: str
    title: str
    area: str
    area_title: str
    source: str
    recorded_at: str
    stage: RepairStage
    stage_title: str
    reason: str
    observed: str
    expected: str
    repro: RepairEvidence | None = None
    cause: str | None = None
    phase: RepairPhase | None = None
    proof: str
    regression_test: str | None = None
    before: RepairEvidence | None = None
    after: RepairEvidence | None = None
    proof_failure: str | None = None
    sign_off_head: str | None = None
    prompt: str | None = None


class RepairGroup(Model):
    stage: RepairStage
    title: str
    repairs: list[RepairDetail]


class RepairsResponse(Model):
    groups: list[RepairGroup]


class RepairSignOffRequest(Model):
    head: str


class EnvironmentHost(Model):
    ownership: bool
    sandbox: bool
    reason: str


class EnvironmentService(Model):
    name: str
    health: str
    url: str


class EnvironmentIdentity(Model):
    device: int
    inode: int


class EnvironmentRow(Model):
    id: str
    generation: str
    kind: Literal["primary", "phase", "task", "detached", "unknown"]
    current: bool
    branch: str
    worktree: str
    effort: str
    phase: str
    task: str
    owner_class: Literal["human", "job", "none", "unknown"]
    seed: str
    state: str
    health: str
    availability: Literal["available", "unavailable", "removed", "replaced", "unknown"]
    reason: str
    actions: list[Literal["start", "stop", "restart"]]
    identity: EnvironmentIdentity | None
    services: list[EnvironmentService]
    preview_url: str | None = None
    sandbox: bool | None = None
    elapsed_s: int | None = None
    database_isolated: bool | None = None
    cleanup: list[str] | None = None
    stop_disclosure: str | None = None


class EnvironmentsResponse(Model):
    policy_revision: str
    policy: Literal["trusted", "missing", "unavailable"]
    reason: str
    host: EnvironmentHost
    environments: list[EnvironmentRow]


class EnvironmentLogChunk(Model):
    service: str
    text: str


class EnvironmentLogsResponse(Model):
    id: str
    generation: str
    chunks: list[EnvironmentLogChunk]


class EnvironmentActionRequest(Model):
    model_config = ConfigDict(from_attributes=True, extra="forbid")

    action: Literal["start", "stop", "restart"]
    generation: str
    policy_revision: str
    confirm: bool = False


class EnvironmentActionResponse(Model):
    id: str
    action: Literal["start", "stop", "restart"]
    state: str
    generation: str
    health: str
    environment: EnvironmentRow
