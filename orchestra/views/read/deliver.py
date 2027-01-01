"""Live and historical deliver views: a phase run, runner pools, and log tails."""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from orchestra.canon.lifecycle import is_superseded
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.agents.ledger import (
    JobEnd,
    JobStart,
    Ledger,
    LedgerLine,
    ledger_path,
)
from orchestra.conductor.agents.runs import runs_fingerprint
from orchestra.conductor.agents.selection import (
    runner_fault_streak,
    runner_paused_until,
    runner_quota_starts,
    runner_quota_until,
)
from orchestra.conductor.agents.telemetry import (
    DeliverEvent,
    JobEndEntry,
    JobRecord,
    JobStartEntry,
    LegacyJobEntry,
    RunState,
    TelemetryError,
    deliver_root,
    read_deliver_transcript_tail,
    read_events,
    read_jobs,
    read_run_state,
)
from orchestra.conductor.tasks.assignment import referenced_work_item
from orchestra.conductor.tasks.task_detail import EXECUTION_REPORT_TYPE, report_facts
from orchestra.config.agent_config import AgentSettings, Policy, load_agent_settings
from orchestra.score.planning.work_item import WORK_ITEM_TYPE, WorkItem, read_work_item
from orchestra.tools.git import Git

DeliverStep = Literal["step", "wave", "verify", "repair"]
RunnerState = Literal["busy", "idle", "paused", "quota"]
_LOG_NAMES = ("run.json", "events.jsonl", "jobs.jsonl", "merge-request")
_TRANSCRIPT_SUFFIXES = (".transcript", ".md")
_LIVE_STATUSES = ("running", "waiting")
_TAIL_BYTES = 65536


@dataclass(frozen=True, kw_only=True)
class EventGroup:
    group: str
    step: DeliverStep
    events: tuple[DeliverEvent, ...]
    counts: tuple[tuple[str, int], ...]
    cost_usd: float
    tokens_total: int


@dataclass(frozen=True, kw_only=True)
class TaskAttempt:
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
    pool: tuple[str, ...]
    policy: str
    dropped: tuple[str, ...]
    tier_moves: tuple[str, ...]
    prompt_file: str | None
    transcript_file: str | None
    running: bool
    job_id: str | None
    members: tuple[str, ...]


@dataclass(frozen=True, kw_only=True)
class RoleCost:
    role: str
    jobs: int
    tokens_total: int
    cost_usd: float
    share: float


@dataclass(frozen=True, kw_only=True)
class DeliverTotals:
    cost_usd: float
    tokens_total: int
    verify_rounds: int
    elapsed_s: float
    wait_s: float


@dataclass(frozen=True, kw_only=True)
class TierPool:
    tier: str
    policy: Policy
    runners: tuple[str, ...]


@dataclass(frozen=True, kw_only=True)
class RunnerStatus:
    name: str
    state: RunnerState
    phase: str | None
    role: str | None
    task: str | None
    fault_streak: int
    cooldown_end: float | None
    quota_used: int
    quota_max: int | None
    quota_reset: float | None


@dataclass(frozen=True, kw_only=True)
class RunnerPoolsView:
    tiers: tuple[TierPool, ...]
    runners: tuple[RunnerStatus, ...]


@dataclass(frozen=True, kw_only=True)
class PhaseDeliverView:
    phase: str
    run: RunState | None
    event_groups: tuple[EventGroup, ...]
    task_attempts: tuple[TaskAttempt, ...]
    role_costs: tuple[RoleCost, ...]
    totals: DeliverTotals
    runners: RunnerPoolsView


@dataclass(frozen=True, kw_only=True)
class TranscriptTail:
    text: str
    truncated: bool


def phase_deliver_view(
    repo: Path,
    phase: str,
    *,
    tasks: Sequence[Record] = (),
    reports: Sequence[Record] = (),
    now: float | None = None,
) -> PhaseDeliverView:
    """Assemble one phase's deliver view. Reports cover tasks that have no job log."""
    moment = time.time() if now is None else now
    run = read_run_state(repo, phase)
    events = read_events(repo, phase)
    attempts = _attempts(phase, read_jobs(repo, phase), tasks, reports, run)
    return PhaseDeliverView(
        phase=phase,
        run=run,
        event_groups=_event_groups(events),
        task_attempts=tuple(attempts),
        role_costs=_role_costs(attempts),
        totals=_totals(run, events, attempts, moment),
        runners=runner_pools(repo, now=moment),
    )


def runner_pools(repo: Path, *, now: float | None = None) -> RunnerPoolsView:
    """Repo-wide tier pools and each runner's pause, quota, and open assignment."""
    moment = time.time() if now is None else now
    git = Git(repo)
    settings = load_agent_settings(git.root(), git.primary_checkout())
    history = Ledger(ledger_path(repo)).lines()
    open_jobs = _open_assignments(repo, history)
    tiers = tuple(
        TierPool(tier=name, policy=settings.tiers[name].policy, runners=settings.tiers[name].pool)
        for name in settings.tier_order
    )
    seen: set[str] = set()
    statuses: list[RunnerStatus] = []
    for tier in tiers:
        for name in tier.runners:
            if name in seen or name not in settings.runners:
                continue
            seen.add(name)
            statuses.append(_runner_status(settings, name, history, open_jobs.get(name), moment))
    return RunnerPoolsView(tiers=tiers, runners=tuple(statuses))


def read_deliver_transcript(
    repo: Path, phase: str, filename: str, max_bytes: int = _TAIL_BYTES
) -> TranscriptTail:
    """Return the tail of one bare `.transcript` or `.md` file inside the phase directory."""
    if type(max_bytes) is not int or max_bytes < 0:
        raise ValueError("max_bytes must be a non-negative integer")
    raw, cut = read_deliver_transcript_tail(repo, phase, filename, max_bytes)
    if not cut:
        return TranscriptTail(text=raw.decode("utf-8", errors="replace"), truncated=False)
    return TranscriptTail(text=_utf8_tail(raw), truncated=True)


def deliver_fingerprint(repo: Path) -> str:
    """Cover the runner ledger, run states, phase logs, and which transcripts exist."""
    root = deliver_root(repo)
    lines = [_stat_token(ledger_path(repo))]
    if root.is_dir():
        phases = sorted(
            (path for path in root.iterdir() if path.is_dir()),
            key=lambda path: path.name,
        )
        for phase_dir in phases:
            for name in _LOG_NAMES:
                lines.append(_stat_token(phase_dir / name))
            lines.extend(
                _stat_token(path) for path in sorted(phase_dir.glob("visual/*/manifest.json"))
            )
            transcripts = sorted(
                (
                    path
                    for path in phase_dir.iterdir()
                    if path.is_file() and path.name.endswith(_TRANSCRIPT_SUFFIXES)
                ),
                key=lambda path: path.name,
            )
            lines.extend(
                f"{phase_dir.name}/{path.name}"
                if path.name.endswith(".transcript")
                else _stat_token(path)
                for path in transcripts
            )
        lines.append(runs_fingerprint(repo))
    return "\n".join(lines)


def _attempts(
    phase: str,
    jobs: Sequence[JobRecord],
    tasks: Sequence[Record],
    reports: Sequence[Record],
    run: RunState | None,
) -> list[TaskAttempt]:
    attempts = _job_attempts(jobs, _run_is_live(run))
    items = _phase_items(tasks, phase)
    index = {key: item for item in items for key in (item.subject, item.id)}
    covered = _covered_names(attempts, items)
    for record in sorted(reports, key=lambda item: item["recorded_at"]):
        if record["record_type"] != EXECUTION_REPORT_TYPE:
            continue
        name = referenced_work_item(record)
        item = None if name is None else index.get(name)
        if item is None or item.subject in covered or item.id in covered:
            continue
        facts = report_facts(record)
        attempts.append(
            TaskAttempt(
                task=item.subject,
                role="",
                runner=facts.runner,
                status=facts.verdict or facts.result,
                error_kind="none",
                at=record["recorded_at"],
                duration_s=facts.job_duration_s,
                tokens_total=facts.tokens_total,
                cost_usd=facts.cost_usd,
                model=facts.model,
                pool=facts.pool,
                policy=facts.policy,
                dropped=facts.dropped,
                tier_moves=facts.tier_moves,
                prompt_file=None,
                transcript_file=None,
                running=False,
                job_id=None,
                members=(),
            )
        )
    return attempts


def _job_attempts(entries: Sequence[JobRecord], live: bool) -> list[TaskAttempt]:
    starts = {entry.job_id: entry for entry in entries if isinstance(entry, JobStartEntry)}
    ended = {entry.job_id for entry in entries if isinstance(entry, JobEndEntry)}
    attempts: list[TaskAttempt] = []
    for entry in entries:
        if isinstance(entry, JobStartEntry):
            if entry.job_id not in ended:
                attempts.append(_open_attempt(entry, live))
            continue
        if isinstance(entry, LegacyJobEntry):
            attempts.append(_legacy_attempt(entry))
            continue
        start = starts.get(entry.job_id)
        attempts.append(_closed_attempt(start, entry))
    return attempts


def _legacy_attempt(entry: LegacyJobEntry) -> TaskAttempt:
    return TaskAttempt(
        task=entry.name,
        role=entry.role,
        runner=entry.runner,
        status=entry.status,
        error_kind=entry.error_kind,
        at=None,
        duration_s=entry.duration_s,
        tokens_total=entry.tokens_total,
        cost_usd=entry.cost_usd,
        model=entry.model or "",
        pool=entry.pool or (),
        policy=entry.policy or "",
        dropped=entry.dropped or (),
        tier_moves=entry.tier_moves or (),
        prompt_file=None,
        transcript_file=None,
        running=False,
        job_id=None,
        members=(),
    )


def _open_attempt(start: JobStartEntry, live: bool) -> TaskAttempt:
    return TaskAttempt(
        task=start.name,
        role=start.role,
        runner=start.runner,
        status="running" if live else "interrupted",
        error_kind="none",
        at=start.at,
        duration_s=None,
        tokens_total=None,
        cost_usd=None,
        model=start.model or "",
        pool=(),
        policy="",
        dropped=(),
        tier_moves=(),
        prompt_file=start.prompt_file,
        transcript_file=start.transcript_file,
        running=live,
        job_id=start.job_id,
        members=start.members,
    )


def _closed_attempt(start: JobStartEntry | None, end: JobEndEntry) -> TaskAttempt:
    return TaskAttempt(
        task=end.name,
        role=end.role,
        runner=end.runner,
        status=end.status,
        error_kind=end.error_kind,
        at=end.at,
        duration_s=end.duration_s,
        tokens_total=end.tokens_total,
        cost_usd=end.cost_usd,
        model=end.model or ("" if start is None or start.model is None else start.model),
        pool=end.pool,
        policy=end.policy,
        dropped=end.dropped,
        tier_moves=end.tier_moves,
        prompt_file=end.prompt_file or (None if start is None else start.prompt_file),
        transcript_file=end.transcript_file or (None if start is None else start.transcript_file),
        running=False,
        job_id=end.job_id,
        members=end.members or (() if start is None else start.members),
    )


def _phase_items(tasks: Sequence[Record], phase: str) -> list[WorkItem]:
    items: list[WorkItem] = []
    seen: set[str] = set()
    for record in tasks:
        if record["record_type"] != WORK_ITEM_TYPE or is_superseded(record["lifecycle_state"]):
            continue
        item = read_work_item(record)
        if item.phase != phase or item.id in seen:
            continue
        seen.add(item.id)
        items.append(item)
    return items


def _covered_names(attempts: Sequence[TaskAttempt], items: Sequence[WorkItem]) -> set[str]:
    names = {attempt.task for attempt in attempts}
    for attempt in attempts:
        names.update(attempt.members)
    covered = set(names)
    for item in items:
        if item.subject in names or item.id in names:
            covered.add(item.subject)
            covered.add(item.id)
    return covered


def _event_groups(events: Sequence[DeliverEvent]) -> tuple[EventGroup, ...]:
    grouped: dict[str, list[DeliverEvent]] = {}
    for event in events:
        grouped.setdefault(event.group, []).append(event)
    return tuple(_event_group(name, rows) for name, rows in grouped.items())


def _event_group(name: str, events: list[DeliverEvent]) -> EventGroup:
    cost = 0.0
    tokens = 0
    for event in events:
        cost += _number(event.stats, "cost_usd")
        tokens += _whole(event.stats, "tokens_total")
    return EventGroup(
        group=name,
        step=_step(name, events),
        events=tuple(events),
        counts=_counts(events),
        cost_usd=cost,
        tokens_total=tokens,
    )


def _step(name: str, events: Sequence[DeliverEvent]) -> DeliverStep:
    kinds = {event.kind for event in events}
    label = name.lower()
    if "REPAIR" in kinds or label.startswith("repair"):
        return "repair"
    if "VERIFY" in kinds or label.startswith("verify"):
        return "verify"
    if "WAVE" in kinds or label.startswith("wave"):
        return "wave"
    return "step"


def _counts(events: Sequence[DeliverEvent]) -> tuple[tuple[str, int], ...]:
    order: list[str] = []
    totals: dict[str, int] = {}
    for event in events:
        if event.kind not in totals:
            order.append(event.kind)
            totals[event.kind] = 0
        totals[event.kind] += 1
    return tuple((kind, totals[kind]) for kind in order)


def _role_costs(attempts: Sequence[TaskAttempt]) -> tuple[RoleCost, ...]:
    order: list[str] = []
    jobs: dict[str, int] = {}
    tokens: dict[str, int] = {}
    cost: dict[str, float] = {}
    for attempt in attempts:
        if attempt.running or attempt.status == "interrupted":
            continue
        role = attempt.role
        if role not in jobs:
            order.append(role)
            jobs[role] = 0
            tokens[role] = 0
            cost[role] = 0.0
        jobs[role] += 1
        tokens[role] += attempt.tokens_total or 0
        cost[role] += attempt.cost_usd or 0.0
    spent = sum(cost.values())
    return tuple(
        RoleCost(
            role=role,
            jobs=jobs[role],
            tokens_total=tokens[role],
            cost_usd=cost[role],
            share=(cost[role] / spent) if spent else 0.0,
        )
        for role in order
    )


def _totals(
    run: RunState | None,
    events: Sequence[DeliverEvent],
    attempts: Sequence[TaskAttempt],
    now: float,
) -> DeliverTotals:
    finished = [
        attempt for attempt in attempts if not attempt.running and attempt.status != "interrupted"
    ]
    return DeliverTotals(
        cost_usd=sum(attempt.cost_usd or 0.0 for attempt in finished),
        tokens_total=sum(attempt.tokens_total or 0 for attempt in finished),
        verify_rounds=sum(
            1 for event in events if event.kind == "VERIFY" and event.group == "phase-verify"
        ),
        elapsed_s=_elapsed(run, finished, now),
        wait_s=sum(_wait_seconds(event) for event in events if event.kind == "WAIT"),
    )


def _elapsed(run: RunState | None, attempts: Sequence[TaskAttempt], now: float) -> float:
    if run is not None:
        end = now if _run_is_live(run) else _parse_time(run.updated_at).timestamp()
        elapsed = end - _parse_time(run.started_at).timestamp()
        return max(0.0, elapsed)
    return sum(attempt.duration_s or 0.0 for attempt in attempts)


def _wait_seconds(event: DeliverEvent) -> float:
    return _number(event.stats, "wait_s")


def _parse_time(value: str) -> datetime:
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.tzinfo is None:
        return moment.replace(tzinfo=UTC)
    return moment


def _runner_status(
    settings: AgentSettings,
    name: str,
    history: Sequence[LedgerLine],
    assignment: JobStart | None,
    now: float,
) -> RunnerStatus:
    spec = settings.runners[name]
    pause = runner_paused_until(settings, name, history)
    quota_end = runner_quota_until(spec.quota, name, history, now)
    starts = runner_quota_starts(spec.quota, name, history, now)
    state: RunnerState
    if assignment is not None:
        state = "busy"
    elif pause > now:
        state = "paused"
    elif quota_end > now:
        state = "quota"
    else:
        state = "idle"
    return RunnerStatus(
        name=name,
        state=state,
        phase=None if assignment is None else assignment.phase,
        role=None if assignment is None else assignment.role,
        task=None if assignment is None else assignment.task,
        fault_streak=runner_fault_streak(name, history),
        cooldown_end=pause if pause > now else None,
        quota_used=len(starts),
        quota_max=None if spec.quota is None else spec.quota.max_jobs,
        quota_reset=quota_end if quota_end > now else None,
    )


def _open_assignments(repo: Path, history: Sequence[LedgerLine]) -> dict[str, JobStart]:
    ended = {line.job for line in history if isinstance(line, JobEnd)}
    latest: dict[str, JobStart] = {}
    for line in history:
        if isinstance(line, JobStart):
            latest[line.runner] = line
    open_jobs: dict[str, JobStart] = {}
    for runner, start in latest.items():
        if start.job in ended:
            continue
        if start.phase is not None and not _phase_is_live(repo, start.phase):
            continue
        open_jobs[runner] = start
    return open_jobs


def _run_is_live(run: RunState | None) -> bool:
    return run is not None and run.status in _LIVE_STATUSES


def _phase_is_live(repo: Path, phase: str) -> bool:
    return _run_is_live(read_run_state(repo, phase))


def _number(fields: JsonObject, key: str) -> float:
    if key not in fields or fields[key] is None:
        return 0.0
    value = fields[key]
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TelemetryError(f"{key} must be a number")
    return float(value)


def _whole(fields: JsonObject, key: str) -> int:
    if key not in fields or fields[key] is None:
        return 0
    value = fields[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise TelemetryError(f"{key} must be an integer")
    return value


def _stat_token(path: Path) -> str:
    label = f"{path.parent.name}/{path.name}"
    if not path.is_file():
        return f"{label}:missing"
    info = path.stat()
    return f"{label}:{info.st_mtime_ns}:{info.st_size}"


def _utf8_tail(raw: bytes) -> str:
    start = 0
    limit = min(len(raw), 3)
    while start < limit and 0x80 <= raw[start] <= 0xBF:
        start += 1
    return raw[start:].decode("utf-8", errors="replace")
