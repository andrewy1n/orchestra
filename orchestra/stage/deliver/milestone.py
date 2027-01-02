"""Run the open phases of a milestone in order."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from typing import Literal, TextIO, TypeVar

from orchestra.canon.errors import StoreError
from orchestra.canon.job import refuse_job_write
from orchestra.canon.lifecycle import LIVE_STAGED_STATES
from orchestra.canon.payload_view import payload_field, payload_field_equals
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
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
from orchestra.score.lookups import current_phases, latest_record, live_work_items, records_by_field
from orchestra.score.planning.blueprint import current_blueprint_record
from orchestra.score.planning.milestone import current_milestone
from orchestra.score.planning.phase import Phase, landing_base_ref, read_phase
from orchestra.stage import deliver, plan_write
from orchestra.stage.deliver import job, milestone_report, preflight
from orchestra.stage.deliver.evidence import post_merge_blockers
from orchestra.stage.deliver.finish import ClientFor
from orchestra.stage.deliver.merge_loop import merge_client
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

_T = TypeVar("_T")
_PLAN_ATTEMPTS = 3
_LANDING = re.compile(
    r"(?m)^##[^\S\r\n]+Landing[^\S\r\n]*\r?$\n?(.*?)(?=^##[^\S\r\n]+|\Z)", re.DOTALL
)
_BASE = re.compile(r"(?im)^(\s*?(?:[-*][ \t]+)?Base[ \t]*:[ \t]*)(.*?)([ \t]*\r?)$")


@dataclass(frozen=True)
class MilestoneResult:
    result: Literal["ready", "merged", "stopped"]
    reason: str = ""
    phase: str = ""
    detail: str = ""
    url: str = ""

    def to_json(self, run_id: str, duration_s: float) -> JsonObject:
        return {
            "result": self.result,
            "reason": self.reason,
            "phase": self.phase,
            "detail": self.detail,
            "url": self.url,
            "run_id": run_id,
            "duration_s": duration_s,
            "exit_code": {"store-failure": 2, "crash-limit": 2}.get(
                self.reason, int(self.result == "stopped")
            ),
        }


class Refused(OrchestraError, RuntimeError):
    """The milestone cannot start."""


class Stopped(OrchestraError, RuntimeError):
    def __init__(self, reason: str, phase: str, detail: str) -> None:
        super().__init__(detail)
        self.result = MilestoneResult("stopped", reason, phase, detail)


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


class PhaseGate:
    def hold(self, phase: str) -> None:
        pass

    def release(self) -> None:
        pass


NO_GATE = PhaseGate()


@dataclass(frozen=True)
class Steps:
    directory: Path
    stream: TextIO
    cancelled: Callable[[], bool] = lambda: False

    def check_stop(self, phase: str) -> None:
        if self.cancelled():
            raise Stopped("queue-stopped", phase, "The queue stopped.")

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
                counts = state(self.directory)
                previous = counts.get(key, 0)
                failures = previous + 1 if type(previous) is int else 1
                counts[key] = failures
                job.write_json(self.directory / "state.json", counts)
                if failures >= 2:
                    raise Stopped("crash-limit", phase, detail) from error
                self.event(f"{phase}: {detail}")
            else:
                counts = state(self.directory)
                if key in counts:
                    del counts[key]
                    job.write_json(self.directory / "state.json", counts)
                return result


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


def _next_phase(
    workspace: Workspace,
    repo: Path,
    slug: str,
    client_for: ClientFor,
) -> tuple[Record, list[Record], list[milestone_report.CompletedPhase], Phase | None]:
    project = workspace.open()
    records = project.records()
    post_merge_check(records)
    milestone, phases = milestone_records(records, slug)
    completed: list[milestone_report.CompletedPhase] = []
    for phase in phases:
        subject = phase.subject
        if pending_close(project, repo, subject):
            return milestone, records, completed, phase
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
            return milestone, records, completed, phase
        tip = Git(repo).branch_tip(f"{MILESTONE_PREFIX}{slug}")
        if tip is None or not Git(repo).is_ancestor(sha, tip):
            raise Stopped("phase-failed", subject, f"milestone branch does not contain {sha}")
        completed.append(milestone_report.CompletedPhase(phase, landing.url, sha))
    return milestone, records, completed, None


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
) -> MilestoneResult:
    branch = f"{MILESTONE_PREFIX}{slug}"
    run_directory = directory(repo, slug)
    run_directory.mkdir(parents=True, exist_ok=True)
    steps = Steps(run_directory, stream, cancelled)

    def deliver_phase(phase: Phase) -> None:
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
                workspace,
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
                sleep=sleep,
                acquire_lock=True,
            )
        except (preflight.Refused, ProjectConfigError) as error:
            raise Stopped("phase-failed", subject, str(error)) from error
        if result.blocked:
            raise Stopped("phase-failed", subject, result.blocker or result.url)
        if result.result == "ready":
            _ready_stop(workspace, subject)

    def final_pull(milestone: Record, completed: list[milestone_report.CompletedPhase]) -> str:
        post_merge_check(workspace.open().records())
        Git(repo).text("fetch", "--no-tags", "origin", "main")
        client = client_for(repo)
        body = milestone_report.render(repo, milestone, completed)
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

    try:
        steps.call("setup", slug, lambda: _setup(workspace, repo, slug, branch))
        while True:
            milestone, records, completed, phase = steps.call(
                "close check", slug, lambda: _next_phase(workspace, repo, slug, client_for)
            )
            if phase is None:
                url = steps.call(
                    "final pull request", slug, partial(final_pull, milestone, completed)
                )
                result = MilestoneResult("ready", url=url)
                break
            current = phase
            subject = current.subject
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
                        "base-mismatch", subject, f"Landing base is {landing_base_ref(phase)}"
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
                    "base-mismatch", subject, f"Landing base is {landing_base_ref(phase)}"
                )
            steps.call("deliver", subject, partial(deliver_phase, current))
            gate.release()
    except Stopped as stop:
        result = stop.result
        steps.event(f"{result.phase}: {result.reason}: {result.detail}")
    finally:
        gate.release()
    reset_attempts(run_directory)
    return result
