"""Ready rules, places, schedule log and longest chain for milestone runs."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents.telemetry import read_events
from orchestra.conductor.landing.landing import LandingPlaceError, phase_place
from orchestra.config.project_config import MAX_PARALLEL
from orchestra.score.lookups import current_phase
from orchestra.score.planning.phase import Phase, current_phase_model
from orchestra.score.planning.phase_contract import required_phase_slugs
from orchestra.stage.deliver.phase_gate import MilestoneResult


def parallel_limit(value: object) -> int:
    if type(value) is not int or not 1 <= value <= MAX_PARALLEL:
        raise ValueError(f"--parallel must be an integer from 1 to {MAX_PARALLEL}")
    return value


class Places:
    """Count the active phase places shared by a milestone or a queue."""

    def __init__(self, limit: int, condition: threading.Condition | None = None) -> None:
        self.limit = parallel_limit(limit)
        self.condition = condition or threading.Condition()
        self.active = 0

    def try_acquire(self) -> bool:
        with self.condition:
            if self.active >= self.limit:
                return False
            self.active += 1
            return True

    def release(self) -> None:
        with self.condition:
            if self.active > 0:
                self.active -= 1
            self.condition.notify_all()

    @property
    def free(self) -> int:
        with self.condition:
            return self.limit - self.active


def phase_ready(
    phase: Phase,
    records: Sequence[Record],
    closed: set[str],
    milestone_phases: set[str],
) -> bool:
    for required in required_phase_slugs(phase):
        record = current_phase(required, records)
        if record is None or record["lifecycle_state"] != "done":
            return False
        if required in milestone_phases and required not in closed:
            return False
    return True


def missing_requirement(
    phase: Phase,
    records: Sequence[Record],
    closed: set[str],
    milestone_phases: set[str],
) -> str:
    for required in required_phase_slugs(phase):
        record = current_phase(required, records)
        if record is None or record["lifecycle_state"] != "done":
            return required
        if required in milestone_phases and required not in closed:
            return required
    return ""


def ready_order(phases: Sequence[Phase], progress: Callable[[Phase], bool]) -> list[Phase]:
    return sorted(
        phases,
        key=lambda phase: (0 if progress(phase) else 1, phase.ordinal, phase.subject),
    )


def longest_chain(phases: Sequence[Phase]) -> tuple[str, ...]:
    """Return the longest `## Requires` path in the milestone by number of phases."""
    ordered = sorted(phases, key=lambda phase: (phase.ordinal, phase.subject))
    by_slug = {phase.subject: phase for phase in ordered}
    ordinal = {phase.subject: phase.ordinal for phase in ordered}

    def better(candidate: tuple[str, ...], current: tuple[str, ...]) -> bool:
        if len(candidate) != len(current):
            return len(candidate) > len(current)
        return tuple(ordinal[item] for item in candidate) < tuple(ordinal[item] for item in current)

    paths: dict[str, tuple[str, ...]] = {}

    def chain_for(slug: str, visiting: set[str]) -> tuple[str, ...]:
        cached = paths.get(slug)
        if cached is not None:
            return cached
        if slug in visiting:
            return (slug,)
        visiting.add(slug)
        best: tuple[str, ...] = (slug,)
        for required in required_phase_slugs(by_slug[slug]):
            if required not in by_slug or required == slug:
                continue
            prefix = chain_for(required, visiting)
            if slug in prefix:
                continue
            candidate = (*prefix, slug)
            if better(candidate, best):
                best = candidate
        visiting.remove(slug)
        paths[slug] = best
        return best

    winner: tuple[str, ...] = ()
    for phase in ordered:
        candidate = chain_for(phase.subject, set())
        if better(candidate, winner):
            winner = candidate
    return winner


class ScheduleLog:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def _append(self, entry: JsonObject) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as log:
                log.write(json.dumps(entry, sort_keys=True) + "\n")

    def became_active(self, phase: str, limit: int, active: int, time: float) -> None:
        self._append(
            {
                "event": "active",
                "time": time,
                "phase": phase,
                "limit": limit,
                "active": active,
            }
        )

    def ended(
        self,
        phase: str,
        limit: int,
        active: int,
        file_wait_s: float,
        time: float,
    ) -> None:
        self._append(
            {
                "event": "end",
                "time": time,
                "phase": phase,
                "limit": limit,
                "active": active,
                "file_wait_s": file_wait_s,
            }
        )


def read_log(path: Path) -> list[JsonObject]:
    if not path.is_file():
        return []
    entries: list[JsonObject] = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise ValueError(f"{path}: cannot read schedule log: {error}") from error
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            value: JsonValue = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"{path}: invalid schedule line {number}: {error}") from error
        if not isinstance(value, dict):
            raise ValueError(f"{path}: schedule line {number} is not a JSON object")
        event = value.get("event")
        if (
            event not in ("active", "end")
            or not isinstance(value.get("phase"), str)
            or type(value.get("limit")) is not int
            or type(value.get("active")) is not int
            or not isinstance(value.get("time"), (int, float))
            or isinstance(value.get("time"), bool)
        ):
            raise ValueError(f"{path}: schedule line {number} is missing fields")
        if value.get("event") == "end":
            wait = value.get("file_wait_s")
            if not isinstance(wait, (int, float)) or isinstance(wait, bool):
                raise ValueError(f"{path}: schedule line {number} has no file_wait_s")
        entries.append(value)
    return entries


@dataclass(frozen=True)
class ScheduleSummary:
    parallel: int
    peak_active: int
    file_waits: dict[str, float] = field(default_factory=dict)


def summary_from_log(path: Path) -> ScheduleSummary:
    entries = read_log(path)
    limits: list[int] = []
    peaks: list[int] = []
    for entry in entries:
        limit = entry["limit"]
        active = entry["active"]
        if isinstance(limit, int) and not isinstance(limit, bool):
            limits.append(limit)
        if entry["event"] == "active" and isinstance(active, int) and not isinstance(active, bool):
            peaks.append(active)
    waits: dict[str, float] = {}
    for entry in entries:
        if entry["event"] != "end":
            continue
        phase = str(entry["phase"])
        raw = entry.get("file_wait_s", 0.0)
        wait = float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else 0.0
        waits[phase] = waits.get(phase, 0.0) + wait
    return ScheduleSummary(max(limits, default=1), max(peaks, default=0), waits)


def environment_failure_signature(
    workspace: Workspace,
    repo: Path,
    result: MilestoneResult,
    started: float,
) -> list[JsonValue] | None:
    if (
        result.result != "stopped"
        or not result.phase
        or result.reason in {"store-failure", "queue-stopped"}
    ):
        return None
    records = workspace.open().records()
    phase = current_phase_model(result.phase, records)
    if result.reason != "phase-failed" or phase is None:
        return None
    try:
        place = phase_place(phase, repo)
    # nosemgrep: orchestra.fail-loud-except -- a phase with no Landing section has no place to read BLOCKED events from
    except LandingPlaceError:
        return None
    blocked = next(
        (
            event
            for event in reversed(read_events(place.repo, result.phase))
            if event.kind == "BLOCKED"
        ),
        None,
    )
    if (
        blocked is not None
        and blocked.owner == "environment"
        and datetime.fromisoformat(blocked.at).timestamp() >= started
    ):
        return [blocked.fields.get("reason"), blocked.summary]
    return None
