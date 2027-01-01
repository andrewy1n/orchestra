"""What each delivery does now, and the story of one phase run step by step."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path
from typing import Literal

from orchestra.canon.check_run import CheckRun, read_check_runs
from orchestra.canon.types import Record
from orchestra.conductor.agents.conversation import (
    ConversationEntry,
    ConversationPart,
    Verb,
    Verdict,
    VerdictFinding,
    VerdictNote,
    read_conversation,
)
from orchestra.conductor.agents.runs import event_time, live_phases
from orchestra.conductor.agents.telemetry import (
    DeliverEvent,
    JobEndEntry,
    JobRecord,
    JobStartEntry,
    RunState,
    TelemetryInputError,
    deliver_root,
    read_deliver_transcript_tail,
    read_events,
    read_jobs,
    read_run_state,
    read_transcript_from,
)
from orchestra.conductor.verification.evidence.revision import revision_matches
from orchestra.conductor.verification.levels.progress import (
    QUEUED,
    RUNNING,
    WAITING,
    CheckRunProgress,
    check_output_path,
    read_check_runs_progress,
)
from orchestra.conductor.verification.review.reviewer import (
    ReviewerFinding,
    has_readable_verdict,
    parse_reviewer_output,
)
from orchestra.config.agent_config import load_agent_settings
from orchestra.tools.git import Git

StepResult = Literal["running", "finished", "passed", "needs_work", "failed", "interrupted"]
MarkKind = Literal["merge", "blocked", "fault", "refused", "wait"]
CHECKS_ROLE = "checks"
PHASE_TRIGGER = "phase-verify"
_LIVE = ("running", "waiting")
_VERDICT = re.compile(r"(?:```\w*\s*)?(?<![\w-])verdict:\s*(?:PASS|NEEDS[_-]WORK)\b", re.IGNORECASE)
_MARKS: Mapping[str, MarkKind] = {
    "MERGE": "merge",
    "BLOCKED": "blocked",
    "FAULT": "fault",
    "REFUSED": "refused",
    "WAIT": "wait",
}
_TAIL_BYTES = 65536
_SUMMARY_BYTES = 262144
_MARK_LIMIT = 240
_REFUSED = re.compile(r"(.+?: refused, fix \d+ of \d+: )(.*)", re.DOTALL)
_FAILED_CHECK = re.compile(r"(?:^|task check )([\w.-]+): fail\b", re.MULTILINE)
_SUMMARY_LIMIT = 600
_OUTPUT_BYTES = 65536
_USUAL_RUNS = 12
_ROUND = re.compile(r"^r(\d+)-")


@dataclass(frozen=True, kw_only=True)
class StepCheck:
    name: str
    status: str
    started_at: float | None
    seconds: float | None
    queued_s: float
    usual_s: float | None
    reason: str
    output: str


@dataclass(frozen=True, kw_only=True)
class StoryStep:
    id: str
    role: str
    title: str
    started_at: float
    seconds: float | None
    result: StepResult
    model: str
    summary: str
    transcript_file: str | None
    tokens_total: int | None
    cost_usd: float | None
    policy: str
    pool: tuple[str, ...]
    check_run: str | None
    checks: tuple[StepCheck, ...]


@dataclass(frozen=True, kw_only=True)
class StoryMark:
    at: float
    kind: MarkKind
    text: str
    detail: str


@dataclass(frozen=True, kw_only=True)
class PhaseStory:
    phase: str
    running: bool
    stage: str
    waiting_reason: str | None
    waiting_until: str | None
    cost_usd: float | None
    steps: tuple[StoryStep, ...]
    marks: tuple[StoryMark, ...]


@dataclass(frozen=True, kw_only=True)
class Doing:
    verb: Verb | None
    text: str
    since: float | None


@dataclass(frozen=True, kw_only=True)
class LiveStep:
    id: str
    title: str
    model: str
    started_at: float
    checks_done: int
    checks_total: int
    doing: Doing | None


@dataclass(frozen=True, kw_only=True)
class LiveRun:
    phase: str
    stage: str
    started_at: float
    waiting_reason: str | None
    waiting_until: str | None
    steps: tuple[LiveStep, ...]


@dataclass(frozen=True, kw_only=True)
class CheckOutput:
    text: str
    truncated: bool


def live_runs(repo: Path) -> tuple[LiveRun, ...]:
    """Return every phase whose delivery runs now, with the work that is in progress."""
    found: list[LiveRun] = []
    for phase in sorted(live_phases(repo)):
        run = read_run_state(repo, phase)
        if run is None:
            continue
        steps = _steps(repo, phase, run, read_events(repo, phase))
        found.append(
            LiveRun(
                phase=phase,
                stage=run.stage,
                started_at=event_time(run.started_at).timestamp(),
                waiting_reason=run.waiting_reason,
                waiting_until=run.waiting_until,
                steps=tuple(
                    _live_step(repo, phase, step) for step in steps if step.result == "running"
                ),
            )
        )
    return tuple(found)


def phase_story(repo: Path, phase: str, records: Callable[[], Sequence[Record]]) -> PhaseStory:
    """Return the steps of one phase, oldest first.

    `records` gives the check runs of the store. They describe a phase verification that ran
    before check progress was stored.
    """
    run = read_run_state(repo, phase)
    events = read_events(repo, phase)
    steps = [
        replace(step, summary=_summary(repo, phase, step))
        for step in _steps(repo, phase, run, events)
    ]
    steps.extend(_recorded_checks(phase, steps, events, records))
    steps.sort(key=lambda step: step.started_at)
    costs = [step.cost_usd for step in steps if step.cost_usd is not None]
    models = _runner_models(repo) if any(step.pool for step in steps) else {}
    return PhaseStory(
        phase=phase,
        running=run is not None and _is_live(run),
        stage="" if run is None else run.stage,
        waiting_reason=None if run is None else run.waiting_reason,
        waiting_until=None if run is None else run.waiting_until,
        cost_usd=sum(costs) if costs else None,
        steps=tuple(
            replace(step, pool=tuple(dict.fromkeys(models.get(name, name) for name in step.pool)))
            for step in steps
        ),
        marks=_marks(events),
    )


def _runner_models(repo: Path) -> dict[str, str]:
    git = Git(repo)
    runners = load_agent_settings(git.root(), git.primary_checkout()).runners
    return {name: spec.model for name, spec in runners.items() if spec.model}


def phase_conversation(repo: Path, phase: str, filename: str, offset: int) -> ConversationPart:
    if offset < 0:
        raise TelemetryInputError("offset must not be negative")
    part = read_conversation(read_transcript_from(repo, phase, filename, offset), offset)
    return replace(part, entries=tuple(map(_with_verdict, part.entries)))


def _with_verdict(entry: ConversationEntry) -> ConversationEntry:
    """Split a review message into its words and its verdict. The words stay whole on a bad block."""
    start = _VERDICT.search(entry.text) if entry.kind == "say" else None
    if start is None or not has_readable_verdict(entry.text[start.start() :]):
        return entry
    parsed = parse_reviewer_output(entry.text[start.start() :])
    integration = parsed["integration"]
    notes = {
        "Interfaces": integration["interfaces"],
        "Assumptions": integration["assumptions"],
        "Invariants": integration["invariants"],
        "Conflicts": integration["conflicts"],
        "Screens": integration.get("visual", ""),
        "Demonstrations": integration.get("demo", ""),
    }
    return replace(
        entry,
        text=entry.text[: start.start()].strip(),
        verdict=Verdict(
            passed=parsed["verdict"] == "PASS",
            findings=tuple(
                VerdictFinding(
                    kind=finding["kind"],
                    severity=finding["severity"],
                    blocking=bool(finding.get("blocking")),
                    observed=finding["observed"],
                    expected=finding["expected"],
                    consequence=finding.get("consequence", ""),
                    locations=tuple(finding.get("locations", ())),
                )
                for finding in parsed["findings"]
            ),
            notes=tuple(
                VerdictNote(label=label, text=text) for label, text in notes.items() if text
            ),
        ),
    )


def check_output(repo: Path, phase: str, run_id: str, name: str) -> CheckOutput:
    """Return the end of the output of one check. A check that printed nothing has no file."""
    path = check_output_path(repo, phase, run_id, name)
    if not path.is_file():
        return CheckOutput(text="", truncated=False)
    with path.open("rb") as handle:
        size = handle.seek(0, 2)
        start = max(0, size - _OUTPUT_BYTES)
        handle.seek(start)
        text = handle.read().decode("utf-8", errors="replace")
    return CheckOutput(text=text.partition("\n")[2] if start else text, truncated=start > 0)


def _is_live(run: RunState) -> bool:
    return run.status in _LIVE


def _steps(
    repo: Path, phase: str, run: RunState | None, events: Sequence[DeliverEvent]
) -> list[StoryStep]:
    live_since = (
        event_time(run.started_at).timestamp() if run is not None and _is_live(run) else None
    )
    steps = _job_steps(read_jobs(repo, phase), events, live_since)
    usual = _usual_seconds(repo)
    steps.extend(
        _checks_step(progress, usual) for progress in read_check_runs_progress(repo, phase)
    )
    steps.sort(key=lambda step: step.started_at)
    return [_named_repair(step, steps[:index]) for index, step in enumerate(steps)]


def _job_steps(
    jobs: Sequence[JobRecord], events: Sequence[DeliverEvent], live_since: float | None
) -> list[StoryStep]:
    """An open job of an earlier run never ended, so only jobs of the live run can be running."""
    starts = {job.job_id: job for job in jobs if isinstance(job, JobStartEntry)}
    ends = [job for job in jobs if isinstance(job, JobEndEntry)]
    closed = {job.job_id for job in ends}
    found = [_closed_step(starts.get(end.job_id), end, events) for end in ends]
    for start in starts.values():
        if start.job_id in closed:
            continue
        started_at = event_time(start.at).timestamp()
        running = live_since is not None and started_at >= live_since
        found.append(
            StoryStep(
                id=start.job_id,
                role=start.role,
                title=_title(start.role, start.name),
                started_at=started_at,
                seconds=None,
                result="running" if running else "interrupted",
                model=start.model or "",
                summary="",
                transcript_file=start.transcript_file,
                tokens_total=None,
                cost_usd=None,
                policy="",
                pool=(),
                check_run=None,
                checks=(),
            )
        )
    return found


def _closed_step(
    start: JobStartEntry | None, end: JobEndEntry, events: Sequence[DeliverEvent]
) -> StoryStep:
    ended_at = event_time(end.at).timestamp()
    result: StepResult = "finished" if end.status == "ok" else "failed"
    if result == "finished" and end.role == "review":
        result = _review_result(ended_at, events)
    return StoryStep(
        id=end.job_id,
        role=end.role,
        title=_title(end.role, end.name),
        started_at=ended_at - end.duration_s if start is None else event_time(start.at).timestamp(),
        seconds=end.duration_s,
        result=result,
        model=end.model or (start.model if start else None) or "",
        summary="",
        transcript_file=end.transcript_file or (start.transcript_file if start else None),
        tokens_total=end.tokens_total,
        cost_usd=end.cost_usd,
        policy=end.policy,
        pool=end.pool,
        check_run=None,
        checks=(),
    )


def _review_result(ended_at: float, events: Sequence[DeliverEvent]) -> StepResult:
    """Read the verdict event that follows the review, unless another review starts first."""
    for event in events:
        if event.group != "review" or event_time(event.at).timestamp() < ended_at:
            continue
        if event.kind == "VERIFY":
            return "passed" if event.fields.get("passed") is True else "needs_work"
        if event.kind == "ROUTING":
            break
    return "finished"


def _title(role: str, name: str) -> str:
    if role == "review":
        return "Review"
    if role == "outcome":
        return "Outcome"
    if role == "repair":
        found = _ROUND.match(name)
        return f"Repair round {found.group(1)}" if found else "Repair"
    return f"{role.capitalize()} {name}"


def _named_repair(step: StoryStep, before: Sequence[StoryStep]) -> StoryStep:
    if step.role != "repair" or step.result != "running":
        return step
    source = next((item for item in reversed(before) if item.role != "repair"), None)
    if source is None or source.role != CHECKS_ROLE:
        return step
    failed = [check.name for check in source.checks if check.status in ("fail", "timeout")]
    return replace(step, title=f"Repairing {failed[0]}") if len(failed) == 1 else step


def _checks_step(progress: CheckRunProgress, usual: Mapping[str, float]) -> StoryStep:
    checks = tuple(
        StepCheck(
            name=check.name,
            status=check.status
            if progress.state != "interrupted" or check.status not in (QUEUED, RUNNING)
            else "interrupted",
            started_at=check.started_at,
            seconds=check.seconds,
            queued_s=check.queued_s,
            usual_s=usual.get(check.name),
            reason=check.reason,
            output="",
        )
        for check in progress.checks
    )
    return _plain_checks_step(
        step_id=progress.run_id,
        title=_checks_title(progress.trigger, progress.scope),
        started_at=progress.started_at,
        seconds=None if progress.ended_at is None else progress.ended_at - progress.started_at,
        result=_checks_result(checks) if progress.state == "finished" else progress.state,
        check_run=progress.run_id,
        checks=checks,
    )


def _plain_checks_step(
    *,
    step_id: str,
    title: str,
    started_at: float,
    seconds: float | None,
    result: StepResult,
    check_run: str | None,
    checks: tuple[StepCheck, ...],
) -> StoryStep:
    return StoryStep(
        id=step_id,
        role=CHECKS_ROLE,
        title=title,
        started_at=started_at,
        seconds=seconds,
        result=result,
        model="",
        summary="",
        transcript_file=None,
        tokens_total=None,
        cost_usd=None,
        policy="",
        pool=(),
        check_run=check_run,
        checks=checks,
    )


def _checks_title(trigger: str, scope: str) -> str:
    if trigger == PHASE_TRIGGER:
        return "Phase checks"
    if trigger == "task-close":
        return f"Task checks for {scope}"
    return "Landing checks" if trigger == "land" else f"{trigger.capitalize()} checks"


def _checks_result(checks: Sequence[StepCheck]) -> StepResult:
    return "failed" if any(check.status in ("fail", "timeout") for check in checks) else "passed"


def _recorded_checks(
    phase: str,
    steps: Sequence[StoryStep],
    events: Sequence[DeliverEvent],
    records: Callable[[], Sequence[Record]],
) -> list[StoryStep]:
    ends = [event for event in events if event.kind == "VERIFY" and event.group == PHASE_TRIGGER]
    watched = [step for step in steps if step.role == CHECKS_ROLE]
    missing = [event for event in ends if not any(_covers(step, event) for step in watched)]
    if not missing:
        return []
    runs = [
        run
        for run in read_check_runs(records())
        if run.phase == phase and run.trigger == PHASE_TRIGGER and run.check_name != "review"
    ]
    found: list[StoryStep] = []
    previous = 0.0
    for event in ends:
        at = event_time(event.at).timestamp()
        recorded = [
            run
            for run in runs
            if previous < event_time(run.recorded_at).timestamp() <= at + 1.0
            and revision_matches(run.revision, _event_revision(event))
        ]
        previous = at
        if recorded and event in missing:
            found.append(_recorded_step(event, at, recorded))
    return found


def _event_revision(event: DeliverEvent) -> str:
    revision = event.fields.get("revision")
    return revision if isinstance(revision, str) else ""


def _covers(step: StoryStep, event: DeliverEvent) -> bool:
    end = step.started_at + (step.seconds or 0.0)
    return step.title == "Phase checks" and abs(event_time(event.at).timestamp() - end) < 120.0


def _recorded_step(event: DeliverEvent, at: float, runs: Sequence[CheckRun]) -> StoryStep:
    latest = {run.check_name: run for run in runs}
    checks = tuple(
        StepCheck(
            name=name,
            status=run.result,
            started_at=None,
            seconds=run.duration_s,
            queued_s=0.0,
            usual_s=None,
            reason=run.skip_reason or "",
            output=run.record.get("body", ""),
        )
        for name, run in latest.items()
    )
    seconds = sum(check.seconds or 0.0 for check in checks)
    return _plain_checks_step(
        step_id=f"recorded-{event.at}",
        title="Phase checks",
        started_at=at - seconds,
        seconds=seconds,
        result="failed" if event.fields.get("blocked") is True else "passed",
        check_run=None,
        checks=checks,
    )


def _usual_seconds(repo: Path) -> dict[str, float]:
    """The last passing time of each check, from the newest check runs of every phase."""
    root = deliver_root(repo)
    paths = sorted(
        root.glob("*/checks/*/progress.json"), key=lambda path: path.stat().st_mtime, reverse=True
    )[:_USUAL_RUNS]
    runs = [
        run
        for phase in {path.parents[2].name for path in paths}
        for run in read_check_runs_progress(repo, phase)
    ]
    found: dict[str, float] = {}
    for run in sorted(runs, key=lambda item: item.started_at):
        for check in run.checks:
            if check.status == "pass" and check.seconds is not None and not check.reused:
                found[check.name] = check.seconds
    return found


def _marks(events: Sequence[DeliverEvent]) -> tuple[StoryMark, ...]:
    found: list[StoryMark] = []
    for event in events:
        kind = _MARKS.get(event.kind)
        if kind is None or (
            kind == "blocked" and found and event.summary in (found[-1].text, found[-1].detail)
        ):
            continue
        text = _mark_line(event.summary)
        found.append(
            StoryMark(
                at=event_time(event.at).timestamp(),
                kind=kind,
                text=text,
                detail="" if text == event.summary else event.summary,
            )
        )
    return tuple(found)


def _mark_line(summary: str) -> str:
    """Name the failed checks in place of their output. Other long text keeps its first words."""
    refused = _REFUSED.match(summary)
    lead, reasons = refused.groups() if refused else ("", summary)
    failed = list(dict.fromkeys(_FAILED_CHECK.findall(reasons)))
    if failed:
        names = " and ".join(filter(None, (", ".join(failed[:-1]), failed[-1])))
        return f"{lead}{names} failed"
    line = f"{lead}{reasons.partition(chr(10))[0]}"
    return line if len(line) <= _MARK_LIMIT else f"{line[:_MARK_LIMIT].rsplit(' ', 1)[0]}…"


def _summary(repo: Path, phase: str, step: StoryStep) -> str:
    if step.role == CHECKS_ROLE:
        return ""
    if step.result == "running" or step.transcript_file is None:
        return ""
    path = deliver_root(repo) / phase / step.transcript_file
    if not path.is_file():
        return ""
    info = path.stat()
    return _job_summary(
        repo, phase, step.transcript_file, step.role, info.st_mtime_ns, info.st_size
    )


@lru_cache(maxsize=2048)
def _job_summary(repo: Path, phase: str, filename: str, role: str, modified: int, size: int) -> str:
    del modified, size
    raw, cut = read_deliver_transcript_tail(repo, phase, filename, _SUMMARY_BYTES)
    entries = read_conversation(raw.partition(b"\n")[2] if cut else raw).entries
    said = next((entry for entry in reversed(entries) if entry.kind in ("say", "error")), None)
    if said is None:
        return ""
    if role == "review" and said.kind == "say":
        return _review_summary(said.text)
    return _first_paragraph(said.text)


def _review_summary(text: str) -> str:
    if not has_readable_verdict(text):
        return _first_paragraph(text)
    findings = parse_reviewer_output(text)["findings"]
    if not findings:
        return "No findings."
    first = next((item for item in findings if item.get("blocking")), findings[0])
    return _finding_text(first, len(findings) - 1)


def _finding_text(finding: ReviewerFinding, others: int) -> str:
    text = _first_paragraph(finding["observed"])
    if not others:
        return text
    return f"{text} And {others} more {'finding' if others == 1 else 'findings'}."


def _first_paragraph(text: str) -> str:
    paragraphs = [part.strip() for part in text.split("\n\n") if part.strip()]
    spoken = [part for part in paragraphs if not part.startswith("#") or "\n" in part]
    chosen = (spoken or paragraphs or [""])[0]
    plain = re.sub(r"(?m)^#.*$|^[-*] |[`*]", "", chosen) or chosen
    return " ".join(plain.split())[:_SUMMARY_LIMIT]


def _live_step(repo: Path, phase: str, step: StoryStep) -> LiveStep:
    active = (WAITING, QUEUED, RUNNING)
    return LiveStep(
        id=step.id,
        title=step.title,
        model=step.model,
        started_at=step.started_at,
        checks_done=sum(1 for check in step.checks if check.status not in active),
        checks_total=len(step.checks),
        doing=_check_doing(step) if step.role == CHECKS_ROLE else _agent_doing(repo, phase, step),
    )


def _check_doing(step: StoryStep) -> Doing | None:
    for check in step.checks:
        if check.status == RUNNING:
            return Doing(verb="Run", text=check.name, since=check.started_at)
        if check.status == QUEUED:
            return Doing(
                verb=None, text=f"{check.name} waits for the test queue", since=check.started_at
            )
    return None


def _agent_doing(repo: Path, phase: str, step: StoryStep) -> Doing | None:
    if step.transcript_file is None:
        return None
    if not (deliver_root(repo) / phase / step.transcript_file).is_file():
        return None
    raw, cut = read_deliver_transcript_tail(repo, phase, step.transcript_file, _TAIL_BYTES)
    entries = read_conversation(raw.partition(b"\n")[2] if cut else raw).entries
    last = next((entry for entry in reversed(entries) if entry.kind in ("say", "tool")), None)
    return None if last is None else _entry_doing(last)


def _entry_doing(entry: ConversationEntry) -> Doing:
    text = entry.text if entry.kind == "tool" else _first_paragraph(entry.text)
    return Doing(verb=entry.verb, text=text.partition("\n")[0], since=entry.at)
