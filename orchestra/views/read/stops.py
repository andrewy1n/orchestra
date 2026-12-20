"""Owner cost of FAULT, REFUSED and BLOCKED deliver events."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from orchestra.canon.types import JsonObject
from orchestra.conductor.agents.telemetry import (
    DeliverEvent,
    TelemetryError,
    deliver_root,
    events_path,
    read_events,
)

_STOP_KINDS = frozenset({"FAULT", "REFUSED", "BLOCKED"})
_UNKNOWN = "unknown"


class StopsViewError(RuntimeError):
    """An event file could not be read for the stops view."""


@dataclass(frozen=True, kw_only=True)
class OwnerStops:
    owner: str
    count: int
    hours: float


def owner_stops(repo: Path, *, phase: str | None = None) -> tuple[OwnerStops, ...]:
    """Sum stop count and hours per owner across deliver event files."""
    counts: dict[str, int] = {}
    hours: dict[str, float] = {}
    for path in _event_files(repo, phase):
        _add_file(path, _read_events(repo, path), counts, hours)
    return tuple(
        OwnerStops(owner=owner, count=counts[owner], hours=hours[owner]) for owner in sorted(counts)
    )


def render_stops(rows: Sequence[OwnerStops]) -> str:
    lines = ["owner count hours"]
    lines.extend(f"{row.owner} {row.count} {_format_hours(row.hours)}" for row in rows)
    return "\n".join(lines)


def stops_payload(rows: Sequence[OwnerStops]) -> list[JsonObject]:
    return [{"owner": row.owner, "count": row.count, "hours": row.hours} for row in rows]


def _event_files(repo: Path, phase: str | None) -> tuple[Path, ...]:
    if phase is not None:
        return (events_path(repo, phase),)
    root = deliver_root(repo)
    try:
        phases = sorted(path.name for path in root.iterdir() if path.is_dir())
    except FileNotFoundError:
        return ()
    except OSError as exc:
        raise StopsViewError(f"unreadable event file {root}: {exc}") from exc
    return tuple(events_path(repo, name) for name in phases)


def _read_events(repo: Path, path: Path) -> list[DeliverEvent]:
    try:
        return read_events(repo, path.parent.name)
    except (OSError, TelemetryError, UnicodeDecodeError) as exc:
        raise StopsViewError(f"unreadable event file {path}: {exc}") from exc


def _add_file(
    path: Path,
    events: Sequence[DeliverEvent],
    counts: dict[str, int],
    hours: dict[str, float],
) -> None:
    for index, event in enumerate(events):
        if event.kind not in _STOP_KINDS:
            continue
        owner = event.owner if event.owner is not None else _UNKNOWN
        if owner not in counts:
            counts[owner] = 0
            hours[owner] = 0.0
        counts[owner] += 1
        hours[owner] += _event_hours(path, events, index)


def _event_hours(path: Path, events: Sequence[DeliverEvent], index: int) -> float:
    if index + 1 >= len(events):
        return 0.0
    start = _parse_time(path, events[index].at)
    end = _parse_time(path, events[index + 1].at)
    return max(0.0, (end - start).total_seconds() / 3600.0)


def _parse_time(path: Path, value: str) -> datetime:
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise StopsViewError(f"unreadable event file {path}: {exc}") from exc
    if moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment


def _format_hours(value: float) -> str:
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text if text else "0"
