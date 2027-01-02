"""Run the open phases of a milestone, up to one parallel limit."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from queue import SimpleQueue
from threading import Condition, Event, Lock, Thread
from typing import TextIO, TypeVar

from orchestra.canon.errors import StoreError
from orchestra.canon.job import refuse_job_write
from orchestra.canon.lifecycle import LIVE_STAGED_STATES
from orchestra.canon.payload_view import payload_field, payload_field_equals
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.canon.workspace import StoreNotReady, Workspace
from orchestra.conductor.agents.ledger import Clock
from orchestra.conductor.agents.milestone_runs import milestone_dir
from orchestra.conductor.cli.wave_commands import BriefRenderer
from orchestra.conductor.landing.github_pr import github_client
from orchestra.conductor.landing.landing import (
    MILESTONE_PREFIX,
    latest_landing,
    latest_pull_request,
    phase_place,
    update_milestone_branch,
)
from orchestra.conductor.phases.progress.close import pending_close
from orchestra.conductor.verification.review.repair_brief import ArchitectureContext
from orchestra.config.project_config import ProjectConfigError
from orchestra.config.resolve import resolve_worktree
from orchestra.score.lookups import current_phases, latest_record, live_work_items, records_by_field
from orchestra.score.planning.blueprint import current_blueprint_record
from orchestra.score.planning.milestone import current_milestone
from orchestra.score.planning.phase import Phase, landing_base_ref, read_phase
from orchestra.score.planning.phase_shape import shared_files
from orchestra.score.planning.phase_touches import phase_patterns
from orchestra.stage import deliver, plan_write
from orchestra.stage.deliver import job, milestone_report, preflight, queue_claims
from orchestra.stage.deliver.evidence import post_merge_blockers
from orchestra.stage.deliver.finish import ClientFor
from orchestra.stage.deliver.merge_loop import merge_client
from orchestra.stage.deliver.milestone_schedule import (
    Places,
    ScheduleLog,
    environment_failure_signature,
    longest_chain,
    missing_requirement,
    parallel_limit,
    phase_ready,
    ready_order,
    summary_from_log,
)
from orchestra.stage.deliver.phase_gate import NO_GATE, MilestoneResult, PhaseGate, Stopped
from orchestra.stage.deliver.progress import log_directory
from orchestra.stage.deliver.routing import (
    NO_FLAGS,
    AdapterFor,
    NoRunner,
    RunnerFlags,
    Sleep,
    configured_adapter,
)
from orchestra.stage.deliver.sync import sync_main
from orchestra.tools import Git
from orchestra.tools.errors import OrchestraError

__all__ = [
    "NO_GATE",
    "MilestoneResult",
    "PhaseGate",
    "Refused",
    "Steps",
    "Stopped",
    "_next_phase",
    "check_deadline",
    "close_state",
    "directory",
    "milestone_records",
    "plan",
    "post_merge_check",
    "reset_attempts",
    "run",
    "set_landing_base",
    "state",
    "validate_start",
]

_T = TypeVar("_T")
_PLAN_ATTEMPTS = 3
_CANCEL_JOIN_SECONDS = 30
_SHARED_STOPS = {"store-failure", "no-quota", "post-merge-failed"}
_LANDING = re.compile(
    r"(?m)^##[^\S\r\n]+Landing[^\S\r\n]*\r?$\n?(.*?)(?=^##[^\S\r\n]+|\Z)", re.DOTALL
)
_BASE = re.compile(r"(?im)^(\s*?(?:[-*][ \t]+)?Base[ \t]*:[ \t]*)(.*?)([ \t]*\r?)$")


class Refused(OrchestraError, RuntimeError):
    """The milestone cannot start."""


def directory(repo: Path, slug: str) -> Path:
    if not slug or slug in {".", ".."} or "/" in slug or "\\" in slug:
        raise Refused(f"invalid milestone slug {slug!r}")
    return milestone_dir(repo, slug)


def milestone_records(records: list[Record], slug: str) -> tuple[Record, list[Phase]]:
    milestone = current_milestone(slug, records)
    if milestone is None:
        raise Refused(f"milestone {slug!r} does not exist")
    phases = [
        read_phase(record)
        for record in current_phases(records).values()
        if record["lifecycle_state"] in LIVE_STAGED_STATES
        and payload_field_equals(record, "milestone", slug)
    ]
    if not phases:
        raise Refused(f"milestone {slug!r} has no phases")
    return milestone, sorted(phases, key=lambda phase: (phase.ordinal, phase.subject))


def validate_start(workspace: Workspace, slug: str) -> None:
    project = workspace.open()
    refuse_job_write(project.store_path)
    milestone_records(project.records(), slug)


def set_landing_base(project: Project, phase: Phase, branch: str) -> None:
    if landing_base_ref(phase) == branch:
        return
    section = _LANDING.search(phase.body)
    base = _BASE.search(section[1]) if section is not None else None
    if section is None or base is None:
        raise Stopped("base-mismatch", phase.subject, "Landing has no Base line")
    old = base[2]
    wrapped = "`" if old.startswith("`") and old.endswith("`") else ""
    start = section.start(1) + base.start(2)
    end = section.start(1) + base.end(2)
    project.supersede(
        phase.record["id"],
        record_type="score:phase",
        expected_revision=phase.record["revision"],
        body=phase.body[:start] + wrapped + branch + wrapped + phase.body[end:],
    )


def state(directory: Path) -> JsonObject:
    return job.read_json_object(directory / "state.json") or {}


def reset_attempts(directory: Path, *, user_start: bool = False) -> None:
    previous = state(directory) if user_start else {}
    job.write_json(directory / "state.json", {"restarts": previous.get("restarts", 0)})


@dataclass(frozen=True)
class Steps:
    directory: Path
    stream: TextIO
    cancelled: Callable[[], bool] = lambda: False
    state_lock: Lock = field(default_factory=Lock, compare=False, repr=False)
    stop_message: str = "The queue stopped."

    def check_stop(self, phase: str) -> None:
        if self.cancelled():
            raise Stopped("queue-stopped", phase, self.stop_message)

    def event(self, message: str) -> None:
        with (self.directory / "run.log").open("a", encoding="utf-8") as log:
            print(message, file=log)
        print(message, file=self.stream, flush=True)

    def call(self, step: str, phase: str, action: Callable[[], _T]) -> _T:
        key = f"{step}:{phase}"
        while True:
            self.check_stop(phase)
            self.event(f"{phase}: {step}")
            try:
                result = action()
            except Stopped:
                raise
            except Exception as error:
                self.check_stop(phase)
                detail = f"{step}: {type(error).__name__}: {error}"
                cause: BaseException | None = error
                seen: set[int] = set()
                store_failed = False
                while cause is not None and id(cause) not in seen:
                    if isinstance(cause, NoRunner):
                        raise Stopped("no-quota", phase, detail) from error
                    store_failed |= isinstance(cause, (StoreError, StoreNotReady))
                    seen.add(id(cause))
                    cause = cause.__cause__
                if store_failed:
                    raise Stopped("store-failure", phase, detail) from error
                with self.state_lock:
                    counts = state(self.directory)
                    previous = counts.get(key, 0)
                    failures = previous + 1 if type(previous) is int else 1
                    counts[key] = failures
                    job.write_json(self.directory / "state.json", counts)
                if failures >= 2:
                    raise Stopped("crash-limit", phase, detail) from error
                self.event(f"{phase}: {detail}")
            else:
                with self.state_lock:
                    counts = state(self.directory)
                    if key in counts:
                        del counts[key]
                        job.write_json(self.directory / "state.json", counts)
                return result


@dataclass
class _RunStats:
    parallel: int
    longest_chain: tuple[str, ...] = ()
    peak_active: int = 0
    file_waits: dict[str, float] = field(default_factory=dict)
    stops: list[JsonObject] = field(default_factory=list)
    lock: Lock = field(default_factory=Lock, compare=False, repr=False)

    def add_wait(self, phase: str, seconds: float) -> None:
        if seconds <= 0:
            return
        with self.lock:
            self.file_waits[phase] = self.file_waits.get(phase, 0.0) + seconds

    def wait_of(self, phase: str) -> float:
        with self.lock:
            return self.file_waits.get(phase, 0.0)

    def add_stop(self, reason: str, phase: str, detail: str) -> None:
        with self.lock:
            self.stops.append({"reason": reason, "phase": phase, "detail": detail})
            self.file_waits.setdefault(phase, 0.0)

    def apply(self, result: MilestoneResult) -> MilestoneResult:
        with self.lock:
            return replace(
                result,
                parallel=self.parallel,
                peak_active=self.peak_active,
                longest_chain=self.longest_chain,
                file_waits=dict(self.file_waits),
                stops=tuple(dict(stop) for stop in self.stops),
            )


@dataclass
class _ActivePhase:
    phase: Phase
    gate: queue_claims.Gate
    thread: Thread
    started_clock: float


def _phase_progress(progress: dict[str, bool], phase: Phase) -> bool:
    return progress[phase.subject]


def _progress(repo: Path, phase: Phase, records: list[Record]) -> bool:
    if latest_landing(records, phase.subject) is not None:
        return True
    place = phase_place(phase, repo, base=landing_base_ref(phase))
    return place.worktree.exists() or Git(place.repo).branch_tip(place.branch) is not None


def check_deadline(
    repo: Path,
    phase: Phase,
    records: list[Record],
    may_start_phase: Callable[[], bool],
) -> bool:
    started = _progress(repo, phase, records)
    if not started and not may_start_phase():
        raise Stopped("stop-time", phase.subject, "The queue stop time passed.")
    return started


def _setup(workspace: Workspace, repo: Path, slug: str, branch: str) -> None:
    git = Git(repo)
    git.text("fetch", "--no-tags", "origin", "main")
    remote = git.text("ls-remote", "--heads", "origin", f"refs/heads/{branch}")
    if not remote.strip():
        tip = git.branch_tip(branch)
        main = git.resolve("origin/main")
        if main is None:
            raise ValueError("origin/main is missing after fetch")
        if tip is None:
            git.create_branch(branch, main)
        elif tip != main:
            git.text("fetch", "--no-tags", "origin", f"refs/heads/main:refs/heads/{branch}")
            if git.branch_tip(branch) != main:
                raise Stopped("sync-failed", slug, f"{branch} is ahead of origin/main")
        git.push("origin", branch)
    if problem := update_milestone_branch(repo, branch):
        raise Stopped("sync-failed", slug, problem)
    project = workspace.open()
    records = project.records()
    _, phases = milestone_records(records, slug)
    for phase in phases:
        subject = phase.subject
        lifecycle = phase.record["lifecycle_state"]
        if lifecycle == "done" and not pending_close(project, repo, subject):
            continue
        if landing_base_ref(phase) == branch:
            continue
        blueprint = current_blueprint_record(records, subject)
        items = live_work_items(subject, records)
        if blueprint or items or lifecycle == "done":
            raise Stopped("base-mismatch", subject, f"Landing base is {landing_base_ref(phase)}")
        if _progress(repo, phase, records):
            raise Stopped("base-mismatch", subject, f"Landing base is {landing_base_ref(phase)}")
        if lifecycle == "planned":
            set_landing_base(project, phase, branch)


def post_merge_check(records: list[Record]) -> None:
    if subjects := post_merge_blockers(records):
        raise Stopped("post-merge-failed", subjects[0], ", ".join(subjects))


def close_state(
    workspace: Workspace,
    repo: Path,
    slug: str,
    active: set[str],
    client_for: ClientFor,
) -> tuple[
    Record,
    list[Record],
    list[milestone_report.CompletedPhase],
    list[Phase],
    set[str],
    list[Phase],
]:
    project = workspace.open()
    records = project.records()
    post_merge_check(records)
    milestone, phases = milestone_records(records, slug)
    completed: list[milestone_report.CompletedPhase] = []
    open_phases: list[Phase] = []
    closed: set[str] = set()
    for phase in phases:
        subject = phase.subject
        if subject in active:
            continue
        if pending_close(project, repo, subject):
            open_phases.append(phase)
            continue
        place = phase_place(phase, repo)
        landing = latest_pull_request(records, subject)
        if landing is None:
            raise Stopped("phase-failed", subject, "closed phase has no recorded pull request")
        client = merge_client(client_for, place.repo)
        pull = client.pull_request_details(landing.number)
        if pull.state != "MERGED":
            raise Stopped("phase-failed", subject, f"{pull.url} is {pull.state}")
        sha = client.merge_commit_sha(landing.number)
        if (
            pull.base_branch == f"{MILESTONE_PREFIX}{slug}"
            and not job.post_merge_marker(log_directory(place.repo, subject), sha).exists()
        ):
            open_phases.append(phase)
            continue
        tip = Git(repo).branch_tip(f"{MILESTONE_PREFIX}{slug}")
        if tip is None or not Git(repo).is_ancestor(sha, tip):
            raise Stopped("phase-failed", subject, f"milestone branch does not contain {sha}")
        completed.append(milestone_report.CompletedPhase(phase, landing.url, sha))
        closed.add(subject)
    return milestone, records, completed, open_phases, closed, phases


def _next_phase(
    workspace: Workspace,
    repo: Path,
    slug: str,
    client_for: ClientFor,
) -> tuple[Record, list[Record], list[milestone_report.CompletedPhase], Phase | None]:
    milestone, records, completed, open_phases, _, _ = close_state(
        workspace, repo, slug, set(), client_for
    )
    return milestone, records, completed, open_phases[0] if open_phases else None


def _ready_stop(workspace: Workspace, subject: str) -> None:
    records = workspace.open().records()
    landing = latest_pull_request(records, subject)
    decisions = records_by_field(records, "conductor:merge-decision", "phase", subject)
    decision = latest_record(
        record
        for record in decisions
        if landing is not None and payload_field(record, "head") == landing.head_sha
    )
    if decision is None:
        raise Stopped("needs-human", subject, "no merge evidence adapter")
    reasons = payload_field(decision, "reasons")
    details = (
        [reason for reason in reasons if isinstance(reason, str)]
        if isinstance(reasons, list)
        else []
    )
    kinds = {reason.partition(":")[0] for reason in details}
    reason = next(
        (kind for kind in ("migration", "contract-deviation") if kind in kinds), "needs-human"
    )
    raise Stopped(reason, subject, "\n".join(details) or "merge requires human approval")


def plan(
    workspace: Workspace,
    repo: Path,
    phase: Phase,
    *,
    stream: TextIO,
    flags: RunnerFlags,
    adapter_for: AdapterFor,
    clock: Clock,
    sleep: Sleep,
) -> None:
    subject = phase.subject
    project = workspace.open()
    records = project.records()
    post_merge_check(records)
    blueprint = current_blueprint_record(records, subject)
    if blueprint is not None and live_work_items(subject, records):
        return
    if blueprint is None and phase.record["lifecycle_state"] != "planned":
        raise Stopped("plan-refused", subject, f"{subject} is not planned")
    try:
        attempt = partial(
            plan_write.run,
            project,
            repo,
            subject,
            stream=stream,
            flags=flags,
            adapter_for=adapter_for,
            clock=clock,
            sleep=sleep,
        )
        result = attempt()
        for _ in range(_PLAN_ATTEMPTS - 1):
            if result.fields.get("reason") != "records-changed":
                break
            print(f"{subject}: planning inputs changed; plan again", file=stream, flush=True)
            result = attempt()
    except plan_write.PlanRefused as error:
        raise Stopped("plan-refused", subject, str(error)) from error
    if result.result == "stopped":
        reason = result.fields["reason"]
        raise Stopped(
            "no-quota" if reason == "no-runner" else f"plan-{reason}",
            subject,
            str(result.fields["detail"]),
        )


def run(
    workspace: Workspace,
    repo: Path,
    slug: str,
    *,
    cwd: Path,
    stream: TextIO,
    render_brief: BriefRenderer,
    architecture_context: ArchitectureContext,
    flags: RunnerFlags = NO_FLAGS,
    adapter_for: AdapterFor = configured_adapter,
    client_for: ClientFor = github_client,
    clock: Clock = time.time,
    sleep: Sleep = time.sleep,
    may_start_phase: Callable[[], bool] = lambda: True,
    gate: PhaseGate = NO_GATE,
    cancelled: Callable[[], bool] = lambda: False,
    parallel: int = 1,
    places: Places | None = None,
    claims: queue_claims.Claims | None = None,
    handle_interrupt: bool = True,
) -> MilestoneResult:
    branch = f"{MILESTONE_PREFIX}{slug}"
    run_directory = directory(repo, slug)
    run_directory.mkdir(parents=True, exist_ok=True)
    effective_parallel = places.limit if places is not None else parallel_limit(parallel)
    state_lock = Lock()
    steps = Steps(run_directory, stream, cancelled, state_lock=state_lock)
    schedule_log = ScheduleLog(run_directory / "schedule.jsonl")
    stats = _RunStats(effective_parallel)

    def deliver_phase(phase: Phase, active_workspace: Workspace, active_sleep: Sleep) -> None:
        subject = phase.subject
        place = phase_place(phase, repo)
        publication = client_for(place.repo).find_pull_request(place.branch)
        if publication is not None:
            number, url = publication
            pull = merge_client(client_for, place.repo).pull_request_details(number)
            if pull.base_branch != branch:
                raise Stopped("base-mismatch", subject, f"{url} targets {pull.base_branch}")
        try:
            result = deliver.deliver(
                active_workspace,
                repo,
                subject,
                cwd=cwd,
                stream=stream,
                render_brief=render_brief,
                architecture_context=architecture_context,
                flags=flags,
                adapter_for=adapter_for,
                client_for=client_for,
                clock=clock,
                sleep=active_sleep,
                acquire_lock=True,
            )
        except (preflight.Refused, ProjectConfigError) as error:
            raise Stopped("phase-failed", subject, str(error)) from error
        if result.blocked:
            raise Stopped("phase-failed", subject, result.blocker or result.url)
        if result.result == "ready":
            _ready_stop(active_workspace, subject)

    def final_pull(milestone: Record, completed: list[milestone_report.CompletedPhase]) -> str:
        post_merge_check(workspace.open().records())
        Git(repo).text("fetch", "--no-tags", "origin", "main")
        client = client_for(repo)
        summary = summary_from_log(run_directory / "schedule.jsonl")
        body = milestone_report.render(
            repo,
            milestone,
            completed,
            schedule=summary,
            chain=stats.longest_chain,
        )
        return milestone_report.publish(client, branch, milestone, body)

    def sync(phase: Phase, started: bool) -> None:
        if started:
            return
        result = sync_main(
            repo,
            slug,
            flags=flags,
            stream=stream,
            client_for=client_for,
            adapter_for=adapter_for,
            clock=clock,
            sleep=sleep,
        )
        if result.state == "stopped":
            raise Stopped(result.reason, phase.subject, result.detail)

    def run_serial() -> MilestoneResult:
        try:
            while True:
                milestone, records, completed, phase = steps.call(
                    "close check", slug, lambda: _next_phase(workspace, repo, slug, client_for)
                )
                if phase is None:
                    url = steps.call(
                        "final pull request", slug, partial(final_pull, milestone, completed)
                    )
                    return stats.apply(MilestoneResult("ready", url=url))
                current = phase
                subject = current.subject
                stats.peak_active = max(stats.peak_active, 1)
                stats.file_waits.setdefault(subject, 0.0)
                schedule_log.became_active(subject, 1, 1, clock())
                try:
                    if current.record["lifecycle_state"] != "done":
                        started = steps.call(
                            "progress",
                            subject,
                            partial(check_deadline, repo, current, records, may_start_phase),
                        )
                        if (
                            current_blueprint_record(records, subject) is None
                            and phase.record["lifecycle_state"] != "planned"
                        ):
                            raise Stopped("plan-refused", subject, f"{subject} is not planned")
                        if landing_base_ref(phase) != branch:
                            raise Stopped(
                                "base-mismatch",
                                subject,
                                f"Landing base is {landing_base_ref(phase)}",
                            )
                        steps.call("sync", subject, partial(sync, current, started))
                        steps.call(
                            "plan",
                            subject,
                            partial(
                                plan,
                                workspace,
                                repo,
                                current,
                                stream=stream,
                                flags=flags,
                                adapter_for=adapter_for,
                                clock=clock,
                                sleep=sleep,
                            ),
                        )
                        if gate is not NO_GATE:
                            steps.call("claim", subject, partial(gate.hold, subject))
                        if not started:
                            steps.call(
                                "start phase",
                                subject,
                                lambda phase=current: check_deadline(
                                    repo, phase, workspace.open().records(), may_start_phase
                                ),
                            )
                    elif landing_base_ref(phase) != branch:
                        raise Stopped(
                            "base-mismatch",
                            subject,
                            f"Landing base is {landing_base_ref(phase)}",
                        )
                    steps.call(
                        "deliver", subject, partial(deliver_phase, current, workspace, sleep)
                    )
                finally:
                    gate.release()
                    schedule_log.ended(
                        subject,
                        1,
                        0,
                        stats.wait_of(subject),
                        clock(),
                    )
        except Stopped as stop:
            result = stop.result
            if result.phase and not any(
                stop_row.get("phase") == result.phase and stop_row.get("reason") == result.reason
                for stop_row in stats.stops
            ):
                stats.add_stop(result.reason, result.phase, result.detail)
            steps.event(f"{result.phase}: {result.reason}: {result.detail}")
            return stats.apply(result)
        finally:
            gate.release()

    def run_parallel(shared_places: Places, shared_claims: queue_claims.Claims) -> MilestoneResult:
        condition = shared_places.condition
        if shared_claims.condition is not condition:
            shared_claims.condition = condition
        local_stop = Event()
        changed = Event()
        results: SimpleQueue[tuple[str, MilestoneResult | BaseException]] = SimpleQueue()
        active: dict[str, _ActivePhase] = {}
        stopped: set[str] = set()
        signatures: list[list[JsonValue]] = []
        file_wait_since: dict[str, float] = {}
        first_stop: tuple[str, str, str] | None = None
        shared_cause: tuple[str, str, str] | None = None
        failure: BaseException | None = None
        interrupted = False
        cancel_result = False
        stop_deadline: float | None = None
        terminal: MilestoneResult | None = None
        stop_time = False
        stop_time_detail = "The queue stop time passed."
        shutdown_timeout = resolve_worktree(repo, repo).shutdown_timeout_s
        scheduler_steps = Steps(
            run_directory,
            stream,
            cancelled,
            state_lock=state_lock,
            stop_message="The queue stopped.",
        )

        def is_queued_stop() -> bool:
            return cancelled() or shared_claims.stopped.is_set()

        def stopping() -> bool:
            return local_stop.is_set() or is_queued_stop()

        def mark_changed() -> None:
            with condition:
                changed.set()
                condition.notify_all()

        def notify_stop() -> None:
            local_stop.set()
            with condition:
                changed.set()
                condition.notify_all()

        def record_stop(reason: str, phase: str, detail: str) -> None:
            nonlocal first_stop
            stats.add_stop(reason, phase, detail)
            if first_stop is None:
                first_stop = (reason, phase, detail)

        def trigger_shared(reason: str, phase: str, detail: str) -> None:
            nonlocal shared_cause, stop_deadline
            if shared_cause is None:
                shared_cause = (reason, phase, detail)
            if stop_deadline is None:
                stop_deadline = time.monotonic() + shutdown_timeout
            notify_stop()
            shared_claims.stop()

        def process_result(subject: str, outcome: MilestoneResult | BaseException) -> None:
            nonlocal failure, stop_deadline
            if isinstance(outcome, BaseException):
                if failure is None:
                    failure = outcome
                else:
                    failure.add_note(f"Milestone phase {subject} also failed: {outcome!r}")
                if stop_deadline is None:
                    stop_deadline = time.monotonic() + shutdown_timeout
                notify_stop()
                return
            result = outcome
            phase_name = result.phase or subject
            if result.result == "stopped":
                reason = result.reason
                detail = result.detail
                if reason == "queue-stopped" and stopping():
                    record_stop(reason, phase_name, detail)
                    return
                signature = environment_failure_signature(
                    workspace, repo, result, active_started.pop(subject, 0.0)
                )
                if reason in _SHARED_STOPS:
                    record_stop(reason, phase_name, detail)
                    trigger_shared(reason, phase_name, detail)
                    return
                if signature is not None:
                    if signature in signatures:
                        record_stop("environment-failure", phase_name, detail)
                        trigger_shared("environment-failure", phase_name, detail)
                        return
                    signatures.append(signature)
                stopped.add(subject)
                record_stop(reason, phase_name, detail)

        active_started: dict[str, float] = {}

        def finish_active(subject: str) -> None:
            entry = active.pop(subject)
            entry.gate.release()
            shared_places.release()
            schedule_log.ended(
                subject,
                effective_parallel,
                len(active),
                stats.wait_of(subject),
                clock(),
            )

        def handle_outcome(subject: str, outcome: MilestoneResult | BaseException) -> None:
            finish_active(subject)
            active_started[subject] = active_started.get(subject, 0.0)
            process_result(subject, outcome)
            active_started.pop(subject, None)

        def phase_cancelled() -> bool:
            return stopping()

        def phase_sleep_for(subject: str) -> Sleep:
            def wait(seconds: float) -> None:
                if stopping():
                    raise Stopped(
                        "queue-stopped",
                        subject,
                        "The milestone stopped." if local_stop.is_set() else "The queue stopped.",
                    )
                if sleep is time.sleep:
                    with condition:
                        if not stopping():
                            condition.wait_for(stopping, timeout=seconds)
                else:
                    sleep(seconds)
                if stopping():
                    raise Stopped(
                        "queue-stopped",
                        subject,
                        "The milestone stopped." if local_stop.is_set() else "The queue stopped.",
                    )

            return wait

        def phase_work(
            phase: Phase,
            started: bool,
            phase_steps: Steps,
            phase_workspace: Workspace,
            phase_gate: queue_claims.Gate,
            active_sleep: Sleep,
        ) -> MilestoneResult:
            subject = phase.subject
            if phase.record["lifecycle_state"] != "done":
                phase_steps.call(
                    "plan",
                    subject,
                    partial(
                        plan,
                        phase_workspace,
                        repo,
                        phase,
                        stream=stream,
                        flags=flags,
                        adapter_for=adapter_for,
                        clock=clock,
                        sleep=active_sleep,
                    ),
                )
                mark_changed()
                try:
                    phase_steps.call("claim", subject, partial(phase_gate.hold, subject))
                finally:
                    stats.add_wait(subject, phase_gate.waited_s)
                    phase_gate.waited_s = 0.0
                if not started:
                    phase_steps.call(
                        "start phase",
                        subject,
                        lambda: check_deadline(
                            repo,
                            phase,
                            phase_workspace.open().records(),
                            may_start_phase,
                        ),
                    )
            elif landing_base_ref(phase) != branch:
                raise Stopped(
                    "base-mismatch", subject, f"Landing base is {landing_base_ref(phase)}"
                )
            phase_steps.call(
                "deliver", subject, partial(deliver_phase, phase, phase_workspace, active_sleep)
            )
            return MilestoneResult("ready", phase=subject)

        def phase_thread(
            subject: str,
            phase: Phase,
            started: bool,
            phase_gate: queue_claims.Gate,
        ) -> None:
            phase_steps = Steps(
                run_directory,
                stream,
                phase_cancelled,
                state_lock=state_lock,
                stop_message="The milestone stopped.",
            )
            phase_workspace = replace(workspace, opened=None)
            active_sleep = phase_sleep_for(subject)
            try:
                outcome: MilestoneResult | BaseException = phase_work(
                    phase, started, phase_steps, phase_workspace, phase_gate, active_sleep
                )
            except Stopped as stop:
                outcome = stop.result
            except BaseException as error:  # noqa: BLE001 -- handed to the scheduler, which raises it
                outcome = error
            finally:
                phase_gate.release()
            results.put((subject, outcome))
            with condition:
                changed.set()
                condition.notify_all()

        def abandon_active() -> None:
            for subject in list(active):
                entry = active[subject]
                entry.gate.release()
                shared_places.release()
                schedule_log.ended(
                    subject,
                    effective_parallel,
                    len(active) - 1,
                    stats.wait_of(subject),
                    clock(),
                )
                active.pop(subject)
                active_started.pop(subject, None)

        def drain_due(deadline: float) -> bool:
            if time.monotonic() < deadline:
                return False
            abandon_active()
            return True

        def wait_event(
            deadline: float | None,
            waiting_for_place: bool,
            *,
            wake_on_stop: bool = False,
        ) -> None:
            def wake() -> bool:
                if not results.empty() or changed.is_set():
                    return True
                if wake_on_stop and stopping():
                    return True
                return waiting_for_place and shared_places.active < shared_places.limit

            with condition:
                if wake():
                    changed.clear()
                    return
                if deadline is None:
                    condition.wait_for(wake)
                else:
                    condition.wait_for(wake, timeout=max(0.0, deadline - time.monotonic()))
                changed.clear()

        try:
            while True:
                while not results.empty():
                    subject, outcome = results.get_nowait()
                    handle_outcome(subject, outcome)

                if failure is not None and stop_deadline is not None and drain_due(stop_deadline):
                    break
                if (
                    shared_cause is not None
                    and stop_deadline is not None
                    and drain_due(stop_deadline)
                ):
                    break
                if cancel_result and stop_deadline is not None and drain_due(stop_deadline):
                    break
                if stopping() and stop_deadline is None:
                    stop_deadline = time.monotonic() + shutdown_timeout
                if stopping() and stop_deadline is not None and drain_due(stop_deadline):
                    break

                if stopping() and not active:
                    break
                if shared_cause is not None and not active:
                    break
                if failure is not None and not active:
                    break
                if cancel_result and not active:
                    break
                if terminal is not None and not active:
                    break
                if interrupted and not active:
                    break

                drained_stop = stopping()
                if (
                    not drained_stop
                    and failure is None
                    and shared_cause is None
                    and not cancel_result
                ):
                    try:
                        (
                            milestone,
                            records,
                            completed,
                            open_phases,
                            closed,
                            all_phases,
                        ) = scheduler_steps.call(
                            "close check",
                            slug,
                            lambda: close_state(workspace, repo, slug, set(active), client_for),
                        )
                    except Stopped as stop:
                        result = stop.result
                        if result.reason in _SHARED_STOPS or result.reason == "environment-failure":
                            record_stop(result.reason, result.phase, result.detail)
                            trigger_shared(result.reason, result.phase, result.detail)
                            continue
                        if result.phase:
                            record_stop(result.reason, result.phase, result.detail)
                        terminal = result
                        continue
                    milestone_members = {phase.subject for phase in all_phases}
                    schedulable_open = [
                        phase for phase in open_phases if phase.subject not in stopped
                    ]
                    progress_map = {
                        phase.subject: _progress(repo, phase, records) for phase in schedulable_open
                    }
                    ready = [
                        phase
                        for phase in schedulable_open
                        if phase_ready(phase, records, closed, milestone_members)
                    ]
                    ready = ready_order(
                        ready,
                        partial(_phase_progress, progress_map),
                    )
                    active_phases = {
                        phase.subject: phase for phase in all_phases if phase.subject in active
                    }
                    current_phase_map = {phase.subject: phase for phase in all_phases}
                    checked_waiters: set[str] = set()
                    waiting_for_place = False
                    for candidate in ready:
                        subject = candidate.subject
                        if subject in active or subject in stopped:
                            continue
                        if stopping():
                            break
                        if shared_places.active >= shared_places.limit:
                            waiting_for_place = True
                            break
                        blocked = False
                        for active_phase in active_phases.values():
                            witness = shared_files(candidate, active_phase, records)
                            if witness is not None:
                                blocked = True
                                break
                        if blocked:
                            file_wait_since.setdefault(subject, time.monotonic())
                            checked_waiters.add(subject)
                            continue
                        if subject in file_wait_since:
                            stats.add_wait(subject, time.monotonic() - file_wait_since.pop(subject))
                        if not progress_map.get(subject, False) and not may_start_phase():
                            stop_time = True
                            stop_time_detail = "The queue stop time passed."
                            continue
                        if not shared_places.try_acquire():
                            waiting_for_place = True
                            break
                        current = current_phase_map.get(subject, candidate)
                        started = False
                        try:
                            started = scheduler_steps.call(
                                "progress",
                                subject,
                                partial(
                                    check_deadline,
                                    repo,
                                    current,
                                    records,
                                    may_start_phase,
                                ),
                            )
                            if current.record["lifecycle_state"] != "done":
                                if (
                                    current_blueprint_record(records, subject) is None
                                    and current.record["lifecycle_state"] != "planned"
                                ):
                                    raise Stopped(
                                        "plan-refused", subject, f"{subject} is not planned"
                                    )
                                if landing_base_ref(current) != branch:
                                    raise Stopped(
                                        "base-mismatch",
                                        subject,
                                        f"Landing base is {landing_base_ref(current)}",
                                    )
                            elif landing_base_ref(current) != branch:
                                raise Stopped(
                                    "base-mismatch",
                                    subject,
                                    f"Landing base is {landing_base_ref(current)}",
                                )
                        except Stopped as stop:
                            shared_places.release()
                            result = stop.result
                            if result.reason == "stop-time":
                                stop_time = True
                                stop_time_detail = result.detail
                                continue
                            record_stop(result.reason, result.phase or subject, result.detail)
                            if result.reason in _SHARED_STOPS:
                                trigger_shared(
                                    result.reason, result.phase or subject, result.detail
                                )
                            else:
                                stopped.add(subject)
                            continue
                        if (
                            current.record["lifecycle_state"] != "done"
                            and not started
                            and not active
                        ):
                            try:
                                scheduler_steps.call("sync", subject, partial(sync, current, False))
                            except Stopped as stop:
                                shared_places.release()
                                result = stop.result
                                record_stop(result.reason, result.phase, result.detail)
                                terminal = result
                                break
                        if terminal is not None:
                            shared_places.release()
                            break
                        started_clock = clock()
                        gate_phase = queue_claims.Gate(
                            shared_claims,
                            lambda phase_name, target=subject: phase_patterns(
                                target, workspace.open().records()
                            ),
                            lambda message: scheduler_steps.event(message),
                            milestone_stop=local_stop,
                            queue_stop=is_queued_stop,
                        )
                        thread = Thread(
                            target=phase_thread,
                            args=(subject, current, started, gate_phase),
                            daemon=True,
                        )
                        active[subject] = _ActivePhase(current, gate_phase, thread, started_clock)
                        active_started[subject] = started_clock
                        stats.peak_active = max(stats.peak_active, len(active))
                        stats.file_waits.setdefault(subject, 0.0)
                        schedule_log.became_active(
                            subject, effective_parallel, len(active), started_clock
                        )
                        active_phases[subject] = current
                        thread.start()
                    for subject in list(file_wait_since):
                        if subject not in checked_waiters:
                            stats.add_wait(subject, time.monotonic() - file_wait_since.pop(subject))
                    if terminal is not None and not active:
                        break
                    if not active and not stopping():
                        if open_phases and all(phase.subject in stopped for phase in open_phases):
                            if first_stop is not None:
                                terminal = MilestoneResult(
                                    "stopped", first_stop[0], first_stop[1], first_stop[2]
                                )
                            break
                        if not schedulable_open and not open_phases:
                            try:
                                url = scheduler_steps.call(
                                    "final pull request",
                                    slug,
                                    partial(final_pull, milestone, completed),
                                )
                            except Stopped as stop:
                                result = stop.result
                                if result.phase:
                                    record_stop(result.reason, result.phase, result.detail)
                                terminal = result
                                break
                            return stats.apply(MilestoneResult("ready", url=url))
                        if (
                            ready
                            and stop_time
                            and all(not progress_map.get(phase.subject, False) for phase in ready)
                        ):
                            if first_stop is not None:
                                terminal = MilestoneResult(
                                    "stopped", first_stop[0], first_stop[1], first_stop[2]
                                )
                            else:
                                lowest = ready[0]
                                record_stop("stop-time", lowest.subject, stop_time_detail)
                                terminal = MilestoneResult(
                                    "stopped", "stop-time", lowest.subject, stop_time_detail
                                )
                            break
                        if not ready:
                            if first_stop is not None:
                                terminal = MilestoneResult(
                                    "stopped", first_stop[0], first_stop[1], first_stop[2]
                                )
                                break
                            if stop_time:
                                lowest = sorted(
                                    schedulable_open,
                                    key=lambda phase: (phase.ordinal, phase.subject),
                                )[0]
                                record_stop("stop-time", lowest.subject, stop_time_detail)
                                terminal = MilestoneResult(
                                    "stopped", "stop-time", lowest.subject, stop_time_detail
                                )
                                break
                            lowest = sorted(
                                schedulable_open,
                                key=lambda phase: (phase.ordinal, phase.subject),
                            )[0]
                            required = missing_requirement(
                                lowest, records, closed, milestone_members
                            )
                            detail = (
                                f"phase {lowest.subject} requires {required}"
                                if required
                                else f"phase {lowest.subject} cannot become ready"
                            )
                            record_stop("plan-refused", lowest.subject, detail)
                            terminal = MilestoneResult(
                                "stopped", "plan-refused", lowest.subject, detail
                            )
                            break
                    wait_deadline = stop_deadline if stopping() else None
                    wait_event(
                        wait_deadline,
                        waiting_for_place,
                        wake_on_stop=not stopping(),
                    )
                    continue

                if not active:
                    break
                deadline = stop_deadline if stopping() else None
                wait_event(deadline, False, wake_on_stop=not stopping())
        except KeyboardInterrupt:
            if not handle_interrupt:
                notify_stop()
                abort_deadline = time.monotonic() + _CANCEL_JOIN_SECONDS
                while active and time.monotonic() < abort_deadline:
                    while not results.empty():
                        subject, outcome = results.get_nowait()
                        handle_outcome(subject, outcome)
                    if active:
                        wait_event(abort_deadline, False)
                abandon_active()
                raise
            cancel_result = True
            notify_stop()
            shared_claims.notify()
            stop_deadline = time.monotonic() + _CANCEL_JOIN_SECONDS
            while active and time.monotonic() < stop_deadline:
                while not results.empty():
                    subject, outcome = results.get_nowait()
                    handle_outcome(subject, outcome)
                if active:
                    wait_event(stop_deadline, False)
            abandon_active()
        finally:
            for subject in list(active):
                entry = active[subject]
                entry.gate.release()
                shared_places.release()
                schedule_log.ended(
                    subject,
                    effective_parallel,
                    len(active) - 1,
                    stats.wait_of(subject),
                    clock(),
                )
                active.pop(subject)
                active_started.pop(subject, None)

        if failure is not None:
            raise failure
        if interrupted:
            raise KeyboardInterrupt
        if cancel_result:
            result = MilestoneResult(
                "stopped", "cancelled", slug, "The worker received a cancel signal."
            )
            steps.event(f"{result.phase}: {result.reason}: {result.detail}")
            return stats.apply(result)
        if shared_cause is not None:
            reason, phase_name, detail = shared_cause
            result = MilestoneResult("stopped", reason, phase_name, detail)
            steps.event(f"{phase_name}: {reason}: {detail}")
            return stats.apply(result)
        if first_stop is not None:
            reason, phase_name, detail = first_stop
            result = MilestoneResult("stopped", reason, phase_name, detail)
            steps.event(f"{phase_name}: {reason}: {detail}")
            return stats.apply(result)
        if terminal is not None:
            assert isinstance(terminal, MilestoneResult)
            steps.event(f"{terminal.phase}: {terminal.reason}: {terminal.detail}")
            return stats.apply(terminal)
        if stop_time:
            record_stop("stop-time", slug, stop_time_detail)
            result = MilestoneResult("stopped", "stop-time", slug, stop_time_detail)
            steps.event(f"{result.phase}: {result.reason}: {result.detail}")
            return stats.apply(result)
        if stopping():
            detail = "The milestone stopped." if local_stop.is_set() else "The queue stopped."
            record_stop("queue-stopped", slug, detail)
            result = MilestoneResult("stopped", "queue-stopped", slug, detail)
            steps.event(f"{result.phase}: {result.reason}: {result.detail}")
            return stats.apply(result)
        # All phases closed but no result was returned above.
        result = MilestoneResult("ready")
        return stats.apply(result)

    try:
        steps.call("setup", slug, lambda: _setup(workspace, repo, slug, branch))
        project = workspace.open()
        _, initial_phases = milestone_records(project.records(), slug)
        stats.longest_chain = longest_chain(initial_phases)
        if effective_parallel == 1:
            if handle_interrupt:
                try:
                    result = run_serial()
                except KeyboardInterrupt:
                    result = MilestoneResult(
                        "stopped", "cancelled", slug, "The worker received a cancel signal."
                    )
                    steps.event(f"{result.phase}: {result.reason}: {result.detail}")
            else:
                result = run_serial()
        else:
            if places is None:
                condition = Condition()
                places = Places(effective_parallel, condition)
                if claims is None:
                    claims = queue_claims.Claims(condition)
            assert claims is not None
            result = run_parallel(places, claims)
    except Stopped as stop:
        result = stop.result
        steps.event(f"{result.phase}: {result.reason}: {result.detail}")
        if result.phase and not stats.stops:
            stats.add_stop(result.reason, result.phase, result.detail)
    with state_lock:
        reset_attempts(run_directory)
    return stats.apply(result)
