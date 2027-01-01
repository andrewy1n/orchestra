"""Every deliver run of the last days, with its jobs and the state of its phase."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

import orchestra.views.read.store as store
from orchestra.canon.lifecycle import OPEN_STAGED_STATES
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.agents.runs import (
    STOP_LABELS,
    DeliverRun,
    RunOutcome,
    StoppedRun,
    deliver_runs,
    event_time,
    live_phases,
    resume_prompt,
    stopped_runs,
)
from orchestra.conductor.agents.telemetry import (
    DeliverEvent,
    JobEndEntry,
    JobRecord,
    JobStartEntry,
    read_events,
    read_jobs,
    read_run_state,
)
from orchestra.conductor.agents.types import ErrorKind
from orchestra.conductor.phases.progress.phase_progress import phase_counts
from orchestra.score.lookups import current_phases
from orchestra.score.planning.effort import record_effort
from orchestra.score.planning.phase import phase_title
from orchestra.views.read.pull_requests import PullRequestListing, phase_pull_request

RUN_WINDOW = timedelta(days=7)
_LOG_SLACK = timedelta(seconds=5)

RunPhaseState = Literal["running", "stopped", "ready", "merged", "idle"]


@dataclass(frozen=True, kw_only=True)
class RunJob:
    role: str
    name: str
    runner: str
    model: str
    started_at: datetime
    duration_s: float | None
    tokens_total: int | None
    error_kind: ErrorKind


@dataclass(frozen=True, kw_only=True)
class RunRow:
    phase: str
    run_id: str
    started_at: datetime
    ended_at: datetime | None
    outcome: RunOutcome
    cause: str
    detail: str
    tasks_merged: int
    jobs: tuple[RunJob, ...]
    next_run_at: datetime | None


@dataclass(frozen=True, kw_only=True)
class RunPhase:
    subject: str
    title: str
    effort: str
    state: RunPhaseState
    stage: str
    prompt: str
    merged_at: datetime | None
    runs: int
    stops_in_a_row: int
    ended_runs_s: float
    tokens_total: int
    tasks_done: int
    tasks_total: int


@dataclass(frozen=True, kw_only=True)
class RunsView:
    since: datetime
    older: int
    phases: tuple[RunPhase, ...]
    runs: tuple[RunRow, ...]


def runs_view(target: Project, now: datetime, pull_requests: PullRequestListing) -> RunsView:
    """Return the runs that ended inside the window, newest first, and their phases.

    A phase that runs or waits after a stop is in the answer with no run inside the window.
    """
    root = target.project_root
    history = deliver_runs(root)
    live = live_phases(root)
    stopped = stopped_runs(history, live)
    records = store.catalog_records(target)
    known = current_phases(records)
    since = now - RUN_WINDOW
    rows: list[RunRow] = []
    phases: list[RunPhase] = []
    older = 0
    for name, runs in history.items():
        jobs = read_jobs(root, name)
        events = read_events(root, name)
        phase = _phase(
            root,
            records,
            known.get(name),
            name,
            runs,
            stopped.get(name),
            jobs,
            pull_requests,
            name in live,
        )
        shown = [
            _row(run, runs[index + 1] if index + 1 < len(runs) else None, jobs, events)
            for index, run in enumerate(runs)
            if run.ended_at is None or run.ended_at >= since
        ]
        older += len(runs) - len(shown)
        rows.extend(shown)
        if shown or phase.state in ("running", "stopped"):
            phases.append(phase)
    rows.sort(key=lambda row: row.started_at, reverse=True)
    return RunsView(since=since, older=older, phases=tuple(phases), runs=tuple(rows))


def _phase(
    root: Path,
    records: Sequence[Record],
    record: Record | None,
    name: str,
    runs: Sequence[DeliverRun],
    stopped: StoppedRun | None,
    jobs: Sequence[JobRecord],
    pull_requests: PullRequestListing,
    live: bool,
) -> RunPhase:
    found = phase_pull_request(records, record, root, pull_requests) if record else None
    merged_at = next(
        (item.merged_at for item in pull_requests if found and item.number == found.number), None
    )
    merged = found is not None and found.state == "merged"
    state = _state(record, runs[-1], stopped, merged, live)
    run = read_run_state(root, name) if state == "running" else None
    counts = phase_counts(records, name)
    return RunPhase(
        subject=name,
        title=phase_title(record) if record else name,
        effort=(record_effort(record) or "") if record else "",
        state=state,
        stage=run.stage if run else "",
        prompt=resume_prompt(runs[-1]) if state == "stopped" else "",
        merged_at=merged_at,
        runs=len(runs),
        stops_in_a_row=stopped.in_a_row if stopped else 0,
        ended_runs_s=sum(
            (run.ended_at - run.started_at).total_seconds() for run in runs if run.ended_at
        ),
        tokens_total=sum(
            job.tokens_total or 0 for job in jobs if not isinstance(job, JobStartEntry)
        ),
        tasks_done=counts.done,
        tasks_total=counts.total,
    )


def _state(
    record: Record | None,
    latest: DeliverRun,
    stopped: StoppedRun | None,
    merged: bool,
    live: bool,
) -> RunPhaseState:
    if live or latest.outcome == "running":
        return "running"
    if merged or latest.outcome == "merged":
        return "merged"
    if record is None or record["lifecycle_state"] not in OPEN_STAGED_STATES:
        return "idle"
    if stopped is not None:
        return "stopped"
    return "ready" if latest.outcome == "ready" else "idle"


def _row(
    run: DeliverRun,
    following: DeliverRun | None,
    jobs: Sequence[JobRecord],
    events: Sequence[DeliverEvent],
) -> RunRow:
    return RunRow(
        phase=run.phase,
        run_id=run.run_id,
        started_at=run.started_at,
        ended_at=run.ended_at,
        outcome=run.outcome,
        cause=STOP_LABELS.get(run.cause, run.cause),
        detail=run.detail,
        tasks_merged=_tasks_merged(run, events),
        jobs=_jobs(run, jobs),
        next_run_at=following.started_at if following else None,
    )


def _during(run: DeliverRun, at: str) -> bool:
    moment = event_time(at)
    return run.started_at - _LOG_SLACK <= moment and (
        run.ended_at is None or moment <= run.ended_at + _LOG_SLACK
    )


def _tasks_merged(run: DeliverRun, events: Sequence[DeliverEvent]) -> int:
    merged: set[str] = set()
    for event in events:
        names = event.fields.get("merged")
        if event.kind == "MERGE" and isinstance(names, list) and _during(run, event.at):
            merged.update(name for name in names if isinstance(name, str))
    return len(merged)


def _jobs(run: DeliverRun, entries: Sequence[JobRecord]) -> tuple[RunJob, ...]:
    """Return the jobs that ended in this run, and the open jobs of a run that is live."""
    ends = [entry for entry in entries if isinstance(entry, JobEndEntry)]
    closed = {entry.job_id for entry in ends}
    found = [
        RunJob(
            role=entry.role,
            name=entry.name,
            runner=entry.runner,
            model=entry.model or "",
            started_at=event_time(entry.at) - timedelta(seconds=entry.duration_s),
            duration_s=entry.duration_s,
            tokens_total=entry.tokens_total,
            error_kind=entry.error_kind,
        )
        for entry in ends
        if _during(run, entry.at)
    ]
    if run.ended_at is None:
        found.extend(
            RunJob(
                role=entry.role,
                name=entry.name,
                runner=entry.runner,
                model=entry.model or "",
                started_at=event_time(entry.at),
                duration_s=None,
                tokens_total=None,
                error_kind="none",
            )
            for entry in entries
            if isinstance(entry, JobStartEntry)
            and entry.job_id not in closed
            and _during(run, entry.at)
        )
    return tuple(sorted(found, key=lambda job: job.started_at))
