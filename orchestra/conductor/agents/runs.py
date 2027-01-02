"""Deliver runs read from the run directories beside the phase logs.

`events.jsonl` misses a run that crashed, so `result.json` decides how a run ended.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from orchestra.canon.errors import StoreLockError
from orchestra.canon.types import JsonObject
from orchestra.conductor.agents.milestone_runs import milestone_runs_fingerprint
from orchestra.conductor.agents.telemetry import (
    DeliverEvent,
    TelemetryError,
    deliver_root,
    phase_deliver_dir,
    process_alive,
    read_events,
    read_run_state,
)
from orchestra.score.workflow.workflow_blockers import PhaseDependencyError
from orchestra.tools.cli_tool import read_json
from orchestra.tools.git import Git

RunOutcome = Literal["running", "ready", "merged", "stopped", "cancelled", "no-result"]

STOP_LABELS: Mapping[str, str] = {
    "base-failure": "Base branch failed",
    "environment": "Environment not ready",
    "contract-repo": "Contract conflict",
    "contract-gate": "Contract conflict",
    "contract-contradiction": "Contract conflict",
    "unspecified": "Agent reported a blocker",
    "repair-stalled": "Repair stopped",
    "repair-no-input": "Nothing to repair",
    "review-blocking": "Review found a problem",
    "task-refused": "Checks refused a task",
    "needs-human": "A person must decide",
    "merge-refused": "Merge refused",
    "unmerged": "Work did not merge",
    "gate": "Phase gate not met",
    "land-checks": "Landing checks failed",
    "store-locked": "Store locked",
    "dependency": "Unmet dependency",
    "crashed": "Run crashed",
    "no-result": "No result recorded",
    "untyped": "Delivery stopped",
}
NO_REASON = "The run recorded no reason."
_STORE_LOCK_SIGNS = ("database is locked", "wal_insert_begin failed")
_DEPENDENCY_SIGN = "depends on phase"
_EVENT_SLACK_S = 1.0


def crash_error_kind(error: BaseException) -> Literal["store-locked", "dependency"] | None:
    current: BaseException | None = error
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        if isinstance(current, StoreLockError):
            return "store-locked"
        if isinstance(current, PhaseDependencyError):
            return "dependency"
        seen.add(id(current))
        current = current.__cause__
    return None


@dataclass(frozen=True, kw_only=True)
class DeliverRun:
    phase: str
    run_id: str
    started_at: datetime
    ended_at: datetime | None
    outcome: RunOutcome
    cause: str = ""
    detail: str = ""


@dataclass(frozen=True, kw_only=True)
class StoppedRun:
    run: DeliverRun
    in_a_row: int


def phase_runs(repo: Path, phase: str) -> tuple[DeliverRun, ...]:
    """Return every run of one phase that started, oldest first."""
    if _logs_root(repo) is None:
        return ()
    runs = phase_deliver_dir(repo, phase) / "runs"
    if not runs.is_dir():
        return ()
    started = [
        (_started_at(directory), directory)
        for directory in runs.iterdir()
        if (directory / "ready.json").is_file()
    ]
    if not started:
        return ()
    events = read_events(repo, phase)
    history = sorted(started)
    return tuple(
        _run(phase, directory, started_at, events, latest=directory == history[-1][1])
        for started_at, directory in history
    )


def deliver_runs(repo: Path) -> dict[str, tuple[DeliverRun, ...]]:
    """Return the runs of every phase with deliver logs in this repository."""
    root = _logs_root(repo)
    if root is None:
        return {}
    phases = sorted(path.name for path in root.iterdir() if path.is_dir())
    return {phase: runs for phase in phases if (runs := phase_runs(repo, phase))}


def live_phases(repo: Path) -> frozenset[str]:
    """Return every phase that a delivery works on now.

    A milestone run drives its phases without a run directory for each one.
    """
    root = _logs_root(repo)
    if root is None:
        return frozenset()
    names = [path.parent.name for path in root.glob("*/run.json")]
    return frozenset(
        name
        for name in names
        if (state := read_run_state(repo, name)) is not None
        and state.status in ("running", "waiting")
    )


def stopped_runs(
    runs: Mapping[str, Sequence[DeliverRun]], live: Collection[str] = ()
) -> dict[str, StoppedRun]:
    """Return each phase whose latest run ended without finishing.

    A run that a person cancelled does not count, and neither does a phase in `live`.
    """
    found: dict[str, StoppedRun] = {}
    for phase, history in runs.items():
        if phase in live:
            continue
        in_a_row = 0
        for run in reversed(history):
            if run.outcome not in ("stopped", "no-result"):
                break
            in_a_row += 1
        if in_a_row:
            found[phase] = StoppedRun(run=history[-1], in_a_row=in_a_row)
    return found


def resume_prompt(run: DeliverRun) -> str:
    reason = run.detail or NO_REASON
    return (
        f"The last delivery run of phase {run.phase} stopped. Reason: {reason}\n"
        f"Fix the cause. Then run `deliver {run.phase}`."
    )


def runs_fingerprint(repo: Path) -> str:
    """Change when a run starts, ends, or loses its worker."""
    lines: list[str] = []
    for directory in sorted(deliver_root(repo).glob("*/runs/*")):
        started = (directory / "ready.json").is_file()
        ended = (directory / "result.json").is_file()
        alive = started and not ended and _worker_alive(directory)
        lines.append(f"{directory.name}:{started}:{ended}:{alive}")
    milestone = milestone_runs_fingerprint(repo)
    if milestone:
        lines.append(milestone)
    return "\n".join(lines)


def _logs_root(repo: Path) -> Path | None:
    if Git(repo).find_primary_checkout() is None:
        return None
    root = deliver_root(repo)
    return root if root.is_dir() else None


def _run(
    phase: str,
    directory: Path,
    started_at: datetime,
    events: Sequence[DeliverEvent],
    *,
    latest: bool,
) -> DeliverRun:
    result_path = directory / "result.json"
    if not result_path.is_file():
        if latest and _worker_alive(directory):
            return DeliverRun(
                phase=phase,
                run_id=directory.name,
                started_at=started_at,
                ended_at=None,
                outcome="running",
            )
        return DeliverRun(
            phase=phase,
            run_id=directory.name,
            started_at=started_at,
            ended_at=max(started_at, _modified_at(directory / "worker.log")),
            outcome="no-result",
            cause="no-result",
            detail="The worker ended and wrote no result.",
        )
    result = _read_object(result_path)
    ended_at = max(started_at, _modified_at(result_path))
    outcome = _outcome(result)
    detail = ""
    cause = ""
    if outcome == "stopped":
        detail = _text(result, "blocker") or _text(result, "error").removeprefix(f"{phase}: ")
        cause = _cause(result, detail, events, started_at, ended_at)
    return DeliverRun(
        phase=phase,
        run_id=directory.name,
        started_at=started_at,
        ended_at=ended_at,
        outcome=outcome,
        cause=cause,
        detail=detail,
    )


def _outcome(result: JsonObject) -> RunOutcome:
    if result.get("ok") is True:
        return "merged" if result.get("result") == "merged" else "ready"
    return "cancelled" if result.get("reason") == "cancelled" else "stopped"


def _cause(
    result: JsonObject,
    detail: str,
    events: Sequence[DeliverEvent],
    started_at: datetime,
    ended_at: datetime,
) -> str:
    if result.get("reason") == "crashed":
        kind = result.get("error_kind")
        if isinstance(kind, str) and kind:
            return kind
        if any(sign in detail for sign in _STORE_LOCK_SIGNS):
            return "store-locked"
        return "dependency" if _DEPENDENCY_SIGN in detail else "crashed"
    first = started_at.timestamp() - _EVENT_SLACK_S
    last = ended_at.timestamp() + _EVENT_SLACK_S
    for event in reversed(events):
        if event.kind == "BLOCKED" and first <= event_time(event.at).timestamp() <= last:
            reason = event.fields.get("reason")
            return reason if isinstance(reason, str) and reason else "untyped"
    return "untyped"


def event_time(value: str) -> datetime:
    """Parse the time of an event or a job line."""
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise TelemetryError(f"invalid time {value!r}") from exc
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _started_at(directory: Path) -> datetime:
    path = directory / "ready.json"
    started = _read_object(path).get("started_at")
    if isinstance(started, bool) or not isinstance(started, int | float):
        raise TelemetryError(f"{path}: started_at must be a number")
    return datetime.fromtimestamp(started, UTC)


def _worker_alive(directory: Path) -> bool:
    path = directory / "ready.json"
    pid = _read_object(path).get("worker_pid")
    if isinstance(pid, bool) or not isinstance(pid, int):
        raise TelemetryError(f"{path}: worker_pid must be an integer")
    return process_alive(pid)


def _modified_at(path: Path) -> datetime:
    return datetime.fromtimestamp(path.stat().st_mtime, UTC)


def _read_object(path: Path) -> JsonObject:
    value = read_json(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TelemetryError(f"{path}: value is not a JSON object")
    return value


def _text(entry: JsonObject, key: str) -> str:
    value = entry.get(key)
    return value if isinstance(value, str) else ""
