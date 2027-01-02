from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Literal

from orchestra.canon.errors import RecordShapeError
from orchestra.canon.lifecycle import LIVE_STAGED_STATES
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.landing.gate import format_missing, gate_terms_for, missing_terms
from orchestra.conductor.landing.landing import (
    LandingPlaceError,
    LandingProofError,
    LandingProofState,
    has_published_landing,
    landing_proof_state,
    latest_pull_request,
    parse_landing,
    phase_place,
    proof_packet,
)
from orchestra.conductor.verification.evidence.head_evidence import (
    EvidenceIndex,
    latest_review,
    review_at_head,
)
from orchestra.conductor.verification.requirements import (
    UNVERIFIED,
    BlueprintRequirement,
    blueprint_requirement_status,
    is_verified,
    requirement_status,
)
from orchestra.config.project_config import load_project_config
from orchestra.score.lookups import (
    closing_work_item,
    current_phase,
    current_phases,
    live_work_items,
    prepare_records,
    record_order,
    records_by_field,
)
from orchestra.score.lookups import dependencies as item_dependencies
from orchestra.score.planning.analyze import task_plan_error
from orchestra.score.planning.blueprint import current_blueprint
from orchestra.score.planning.phase import Phase, read_phase
from orchestra.score.workflow.workflow_blockers import WorkflowBlockerError, phase_blockers
from orchestra.score.workflow.workflow_reviews import Step, step_readiness, task_plan_preauthorized
from orchestra.tools import Absent, BranchState, Git, Merged, ReadFailed, Unmerged, branch_state
from orchestra.tools.errors import OrchestraError

Stage = Literal["plan", "build", "verify", "land", "merge", "close"]
PullRequestState = Literal["open", "draft", "merged", "closed", "unknown"]
StageStatus = Literal["done", "current", "pending", "blocked", "unknown"]
VerifyStep = Literal["analyze", "reviewer", "integration-report", "gate", "proof"]
IntegrationState = Literal["not-required", "missing", "failing", "passing"]

STAGES: tuple[Stage, ...] = ("plan", "build", "verify", "land", "merge", "close")


class PhaseProgressError(OrchestraError, ValueError):
    pass


@dataclass(frozen=True)
class PhasePullRequest:
    number: int
    url: str
    state: PullRequestState
    merged_at: datetime | None = None


_UNAVAILABLE = (
    LandingProofError,
    LookupError,
    RecordShapeError,
    WorkflowBlockerError,
    PhaseProgressError,
)


@dataclass(frozen=True)
class StageState:
    stage: Stage
    status: StageStatus


@dataclass(frozen=True)
class Readiness:
    ready: bool
    reason: str = ""


@dataclass(frozen=True)
class ExecutionVerdict:
    result: str
    verdict: str


@dataclass(frozen=True)
class TaskFact:
    subject: str
    lifecycle_state: str
    report: ExecutionVerdict | None


@dataclass(frozen=True)
class AcceptanceHold:
    subject: str
    has_run: bool
    holds: bool


@dataclass(frozen=True)
class VerifyFacts:
    review_at_head: bool
    gate_missing: tuple[str, ...]
    proof_at_head: bool


@dataclass(frozen=True)
class HumanGateFact:
    subject: str


@dataclass(frozen=True)
class PrerequisiteFact:
    subject: str
    lifecycle_state: str


@dataclass(frozen=True)
class PhaseFacts:
    phase: Phase
    lifecycle: str
    spec: Readiness
    design: Readiness
    tasks_review: Readiness
    plan: Readiness
    tasks: tuple[TaskFact, ...]
    acceptances: tuple[AcceptanceHold, ...]
    integration: IntegrationState
    verify: VerifyFacts | None
    landing: LandingProofState | None
    branch: BranchState | None
    gates: tuple[HumanGateFact, ...]
    prerequisites: tuple[PrerequisiteFact, ...]
    has_landing: bool = True
    blueprint: bool = False
    pull_request: PullRequestState | None = None

    @property
    def weight(self) -> Literal["light", "full"] | None:
        return self.phase.weight


@dataclass(frozen=True)
class PhaseCounts:
    counts: dict[str, int] = field(default_factory=dict[str, int])
    planned: int = 0
    done: int = 0
    total: int = 0
    in_progress: tuple[str, ...] = ()


@dataclass(frozen=True)
class PhaseProgress:
    stages: tuple[StageState, ...]
    current: Stage | None
    reason: str
    blocked_by: tuple[str, ...]
    requirements: tuple[BlueprintRequirement, ...] = ()
    pull_request: PhasePullRequest | None = None
    gate_missing: tuple[str, ...] | None = None


def is_draft(records: Sequence[Record], phase: str, state: PullRequestState | None) -> bool:
    """Without a PR state, a blocked latest landing with a PR number means a draft."""
    if state is not None and state != "unknown":
        return state == "draft"
    landing = latest_pull_request(records, phase)
    return landing is not None and landing.result == "blocked"


def phase_counts(records: Sequence[Record], phase: str) -> PhaseCounts:
    return count_phase_items(live_work_items(phase, records))


def count_phase_items(items: Sequence[Record]) -> PhaseCounts:
    counts = {state: 0 for state in LIVE_STAGED_STATES}
    for item in items:
        counts[item["lifecycle_state"]] += 1
    return PhaseCounts(
        counts=counts,
        planned=counts["planned"],
        done=counts["done"],
        total=len(items),
        in_progress=tuple(i["subject"] for i in items if i["lifecycle_state"] == "in_progress"),
    )


def execution_readiness(tasks: Sequence[TaskFact]) -> Readiness:
    if not tasks:
        return Readiness(False, "execution requires a nonempty task plan")
    for task in sorted(tasks, key=lambda task: task.subject):
        if task.lifecycle_state != "done":
            return Readiness(False, f"task {task.subject!r} is not done")
        report = task.report
        if report is None:
            return Readiness(False, f"task {task.subject!r} has no execution report")
        if report.result != "pass" or report.verdict != "pass":
            return Readiness(
                False,
                f"task {task.subject!r} execution report "
                f"result={report.result!r}, verdict={report.verdict!r}",
            )
    return Readiness(True)


def verification_readiness(
    acceptances: Sequence[AcceptanceHold], integration: IntegrationState
) -> Readiness:
    if not acceptances:
        return Readiness(False, "phase has no requirements")
    for acceptance in acceptances:
        if not acceptance.has_run:
            return Readiness(False, f"requirement {acceptance.subject} is {UNVERIFIED}")
        if not acceptance.holds:
            return Readiness(False, f"requirement {acceptance.subject} is failed")
    if integration == "missing":
        return Readiness(False, "phase integration report is missing")
    if integration == "failing":
        return Readiness(False, "phase integration report is not passing")
    return Readiness(True)


def open_verify_step(
    acceptances: Sequence[AcceptanceHold], integration: IntegrationState, verify: VerifyFacts
) -> VerifyStep | None:
    if not acceptances or not all(acceptance.holds for acceptance in acceptances):
        return "analyze"
    if not verify.review_at_head:
        return "reviewer"
    if integration in ("missing", "failing"):
        return "integration-report"
    if verify.gate_missing:
        return "gate"
    if not verify.proof_at_head:
        return "proof"
    return None


def open_blueprint_step(verify: VerifyFacts) -> VerifyStep | None:
    if not verify.review_at_head:
        return "reviewer"
    if verify.gate_missing:
        return "gate"
    return None


def _land_reason(landing: LandingProofState | None) -> str:
    match landing:
        case None | "no-landing":
            return "no-landing"
        case "no-packet":
            return "no-packet"
        case "not-at-head":
            return "stale-proof"
        case "failed":
            return "failed-landing"
        case "landed":
            return "landed"


def _close_state(
    pull_request: PullRequestState | None, branch: BranchState | None
) -> tuple[Stage, str, StageStatus]:
    if pull_request in ("open", "draft"):
        return "merge", "awaiting-merge", "current"
    if pull_request == "closed":
        return "merge", "pr-closed", "current"
    match branch:
        case None:
            return "merge", "branch-unread", "unknown"
        case Unmerged():
            return "merge", "awaiting-merge", "current"
        case Merged() | Absent():
            return "close", "ready-to-close", "current"
        case ReadFailed():
            return "merge", "git-read-failed", "unknown"


def _assess_done() -> PhaseProgress:
    return PhaseProgress(tuple(StageState(stage, "done") for stage in STAGES), None, "", ())


def _blockers(facts: PhaseFacts) -> tuple[tuple[str, ...], str]:
    gates = tuple(gate.subject for gate in facts.gates)
    prerequisites = tuple(
        item.subject for item in facts.prerequisites if item.lifecycle_state != "done"
    )
    parts: list[str] = []
    if gates:
        parts.append("human gate: " + ", ".join(gates))
    if prerequisites:
        parts.append("prerequisite phase not done: " + ", ".join(prerequisites))
    return gates + prerequisites, "; ".join(parts)


def _first_open(facts: PhaseFacts) -> tuple[Stage, str, StageStatus]:
    if facts.pull_request == "merged":
        return "close", "ready-to-close", "current"
    if not facts.spec.ready:
        return "plan", facts.spec.reason or "spec review is missing", "current"
    if not facts.design.ready:
        return "plan", facts.design.reason or "design review is missing", "current"
    if not facts.tasks_review.ready:
        return "plan", facts.tasks_review.reason or "tasks review is missing", "current"
    if not facts.plan.ready:
        return "plan", facts.plan.reason or "task plan is not ready", "current"
    execution = execution_readiness(facts.tasks)
    if not execution.ready:
        return "build", execution.reason, "current"
    if facts.verify is None:
        return "verify", "verify facts unavailable", "unknown"
    step = (
        open_blueprint_step(facts.verify)
        if facts.blueprint
        else open_verify_step(facts.acceptances, facts.integration, facts.verify)
    )
    if step is not None:
        return "verify", step, "current"
    if not facts.has_landing:
        return "close", "ready-to-close", "current"
    if facts.landing != "landed":
        return "land", _land_reason(facts.landing), "current"
    return _close_state(facts.pull_request, facts.branch)


def assess(facts: PhaseFacts) -> PhaseProgress:
    if facts.lifecycle == "done":
        return _assess_done()
    current, reason, status = _first_open(facts)
    blocked_by, blocked_reason = _blockers(facts)
    if blocked_by:
        status = "blocked"
        reason = blocked_reason
    position = STAGES.index(current)
    stages = tuple(
        StageState(
            stage, "done" if index < position else status if index == position else "pending"
        )
        for index, stage in enumerate(STAGES)
    )
    return PhaseProgress(stages, current, reason, blocked_by)


def unavailable_progress(reason: str) -> PhaseProgress:
    return PhaseProgress(tuple(StageState(stage, "unknown") for stage in STAGES), None, reason, ())


def _text(record: Record, field: str) -> str:
    value = record["payload"].get(field)
    return value if isinstance(value, str) else ""


def plan_readiness(records: Sequence[Record], phase: str) -> Readiness:
    error = task_plan_error(records, phase)
    return Readiness(error is None, error or "")


def review_readiness(records: Sequence[Record], phase: Phase, step: Step) -> Readiness:
    if step == "tasks" and task_plan_preauthorized(records, phase.subject, phase.effort):
        return Readiness(True)
    if phase.weight == "light":
        if step in ("spec", "design"):
            return Readiness(True)
        if step == "tasks" and live_work_items(phase.subject, records):
            return Readiness(True)
        if step == "tasks":
            return Readiness(False, "tasks review requires work-items")
    readiness = step_readiness(records, phase.subject, step)
    if readiness.status != "ready":
        return Readiness(False, readiness.reason or f"{step} review is {readiness.status}")
    return Readiness(True)


def task_facts(records: Sequence[Record], phase: str) -> tuple[TaskFact, ...]:
    facts: list[TaskFact] = []
    for item in live_work_items(phase, records):
        report = max(
            records_by_field(records, "conductor:execution-report", "work_item", item["subject"]),
            key=record_order,
            default=None,
        )
        verdict = (
            ExecutionVerdict(_text(report, "result"), _text(report, "verdict"))
            if report is not None
            else None
        )
        facts.append(TaskFact(item["subject"], item["lifecycle_state"], verdict))
    return tuple(facts)


def acceptance_holds(
    records: Sequence[Record], phase: str, head: str | None = None
) -> tuple[AcceptanceHold, ...]:
    return tuple(
        AcceptanceHold(requirement, status.status != UNVERIFIED, is_verified(status.status))
        for requirement, status in requirement_status(records, phase, head).items()
    )


def requires_integration_report(records: Sequence[Record], phase: str) -> bool:
    items = {item["subject"]: item for item in live_work_items(phase, records)}
    closing = closing_work_item(phase, records)
    dependencies = {
        subject: set(item_dependencies(item)) & items.keys() for subject, item in items.items()
    }
    implementation_tasks = set(items) - ({closing["subject"]} if closing is not None else set())
    completed: set[str] = set()
    while implementation_tasks - completed:
        wave = {
            subject
            for subject in implementation_tasks - completed
            if dependencies[subject] <= completed
        }
        if len(wave) != 1:
            return True
        completed.update(wave)
    return False


def integration_state(records: Sequence[Record], phase: Phase) -> IntegrationState:
    reports = [
        record
        for record in records_by_field(
            records, "conductor:integration-report", "phase", phase.subject
        )
        if record["payload"].get("effort") == phase.effort
    ]
    if not reports and (
        phase.weight == "light" or not requires_integration_report(records, phase.subject)
    ):
        return "not-required"
    if not reports:
        return "missing"
    newest = max(reports, key=record_order)
    if newest["payload"].get("result") != "pass" or not _text(newest, "revision"):
        return "failing"
    return "passing"


def _review_head(records: Sequence[Record], phase: Phase) -> str | None:
    index = EvidenceIndex(records)
    review = latest_review(index, phase.subject, phase.effort)
    return (index.check_run(review).revision if review is not None else "") or None


def _gate_missing(
    project: Project,
    records: Sequence[Record],
    phase: Phase,
    git: Callable[[Path], Git],
) -> tuple[str, ...]:
    terms = gate_terms_for(
        records,
        phase,
        phase_place(phase, project.project_root),
        store=project.project_root,
        config=load_project_config(project.project_root),
        git_at=git,
    )
    return tuple(format_missing(missing_terms(terms)))


def blueprint_phase_requirements(
    project: Project,
    records: Sequence[Record],
    phase: Phase,
    *,
    git: Callable[[Path], Git] = Git,
) -> dict[str, BlueprintRequirement]:
    def proof_holds() -> bool:
        if phase.record["lifecycle_state"] == "done":
            return has_published_landing(records, phase.subject)
        try:
            return not _gate_missing(project, records, phase, git)
        # nosemgrep: orchestra.fail-loud-except -- a phase with no landing section has no proof
        except LandingPlaceError:
            return False

    return blueprint_requirement_status(records, phase.subject, proof_holds=proof_holds)


def verify_facts(
    project: Project,
    records: Sequence[Record],
    phase: Phase,
    git: Callable[[Path], Git] = Git,
) -> VerifyFacts:
    index = EvidenceIndex(records)
    review = latest_review(index, phase.subject, phase.effort)
    head = index.check_run(review).revision if review is not None else ""
    at_head = review_at_head(index, phase.subject, phase.effort, head).holds
    return VerifyFacts(
        review_at_head=at_head,
        gate_missing=_gate_missing(project, records, phase, git),
        proof_at_head=proof_packet(records, phase, head) is not None,
    )


def verify_step(
    project: Project,
    records: Sequence[Record],
    phase: Phase,
    git: Callable[[Path], Git] = Git,
) -> VerifyStep | None:
    facts = verify_facts(project, records, phase, git)
    if current_blueprint(records, phase.subject) is not None:
        return open_blueprint_step(facts)
    return open_verify_step(
        acceptance_holds(records, phase.subject, _review_head(records, phase)),
        integration_state(records, phase),
        facts,
    )


def _gates(records: Sequence[Record], phase: Phase) -> tuple[HumanGateFact, ...]:
    return tuple(
        HumanGateFact(blocker.record["subject"])
        for blocker in phase_blockers(records, phase.subject)
    )


def _prerequisites(records: Sequence[Record], phase: Phase) -> tuple[PrerequisiteFact, ...]:
    raw = phase.record["payload"].get("depends_on", [])
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise PhaseProgressError(f"phase {phase.subject!r} has invalid dependencies")
    facts: list[PrerequisiteFact] = []
    for subject in (item for item in raw if isinstance(item, str)):
        record = current_phase(subject, records)
        if record is None:
            raise PhaseProgressError(f"required phase {subject!r} could not be read")
        facts.append(PrerequisiteFact(subject, record["lifecycle_state"]))
    return tuple(facts)


def _landed_branch(project: Project, phase: Phase) -> BranchState:
    place = phase_place(phase, project.project_root)
    return branch_state(place.repo, place.branch, place.base)


def phase_facts(
    project: Project,
    records: Sequence[Record],
    phase: Phase,
    *,
    git: Callable[[Path], Git] = Git,
    pull_request: PullRequestState | None = None,
) -> PhaseFacts:
    lifecycle = phase.record["lifecycle_state"]
    blueprint = current_blueprint(records, phase.subject) is not None
    tasks = task_facts(records, phase.subject)
    if blueprint:
        spec = design = tasks_review = Readiness(True)
        plan = Readiness(bool(tasks), "" if tasks else "phase has no work-items")
    else:
        spec = review_readiness(records, phase, "spec")
        design = review_readiness(records, phase, "design")
        tasks_review = review_readiness(records, phase, "tasks")
        plan = plan_readiness(records, phase.subject)
    reached_verify = (
        spec.ready
        and design.ready
        and tasks_review.ready
        and plan.ready
        and execution_readiness(tasks).ready
        and lifecycle != "done"
    )
    has_landing = parse_landing(phase.body).present
    landing = landing_proof_state(records, phase) if has_landing else None
    return PhaseFacts(
        phase=phase,
        lifecycle=lifecycle,
        spec=spec,
        design=design,
        tasks_review=tasks_review,
        plan=plan,
        tasks=tasks,
        acceptances=()
        if blueprint
        else acceptance_holds(records, phase.subject, _review_head(records, phase)),
        integration="not-required" if blueprint else integration_state(records, phase),
        verify=verify_facts(project, records, phase, git) if reached_verify else None,
        landing=landing,
        branch=_landed_branch(project, phase) if reached_verify and landing == "landed" else None,
        gates=_gates(records, phase),
        prerequisites=_prerequisites(records, phase),
        has_landing=has_landing,
        blueprint=blueprint,
        pull_request=pull_request,
    )


def with_gate_missing(
    project: Project,
    records: Sequence[Record],
    facts: PhaseFacts,
    progress: PhaseProgress,
    *,
    git: Callable[[Path], Git] = Git,
) -> PhaseProgress:
    """Add the missing gate terms to the progress of a phase whose pull request is a draft."""
    if facts.lifecycle == "done" or not is_draft(records, facts.phase.subject, facts.pull_request):
        return progress
    missing = (
        facts.verify.gate_missing
        if facts.verify is not None
        else _gate_missing(project, records, facts.phase, git)
    )
    return replace(progress, gate_missing=missing)


BranchCheck = Callable[[BranchState], None]


def _accept_branch(state: BranchState) -> None:
    return None


def _progress_of(
    project: Project,
    records: Sequence[Record],
    record: Record,
    git: Callable[[Path], Git],
    check_branch: BranchCheck,
    pull_request: PullRequestState | None,
) -> PhaseProgress:
    try:
        facts = phase_facts(
            project, records, read_phase(record), git=git, pull_request=pull_request
        )
        if facts.branch is not None:
            check_branch(facts.branch)
        return with_gate_missing(project, records, facts, assess(facts), git=git)
    except LandingPlaceError as exc:
        return unavailable_progress(str(exc))
    except _UNAVAILABLE as exc:
        return unavailable_progress(f"unavailable: {exc}")


def open_phase_progress(
    project: Project,
    records: Sequence[Record],
    *,
    git: Callable[[Path], Git] = Git,
    check_branch: BranchCheck = _accept_branch,
    pull_requests: Mapping[str, PullRequestState] | None = None,
) -> dict[str, PhaseProgress]:
    states = pull_requests or {}
    with prepare_records(records):
        return {
            slug: _progress_of(project, records, record, git, check_branch, states.get(slug))
            for slug, record in current_phases(records).items()
            if record["lifecycle_state"] != "done"
        }
