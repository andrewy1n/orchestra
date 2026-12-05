from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from dashboard.backend.progress import Progress, build_progress
from orchestra.views.read.snapshot import Snapshot

WORK_NEXT_LIMIT = 5
_EPOCH = datetime.min.replace(tzinfo=timezone.utc)
_UNITS = (
    ("day", timedelta(days=1)),
    ("hour", timedelta(hours=1)),
    ("minute", timedelta(minutes=1)),
)


@dataclass(frozen=True)
class HubItem:
    kind: str
    effort: str
    subject: str
    title: str
    reason: str
    running: bool
    updated_at: datetime | None
    href: str
    area: str
    step: str = ""
    progress: Progress | None = None


@dataclass
class HubView:
    work_next: list[HubItem] = field(default_factory=list)
    needs_you: list[HubItem] = field(default_factory=list)
    active_phases: list[HubItem] = field(default_factory=list)
    generated_at: datetime | None = None


def relative_time(then: datetime | None, now: datetime) -> str:
    if then is None:
        return "a while ago"
    elapsed = max(now - then, timedelta())
    for name, size in _UNITS:
        count = elapsed // size
        if count >= 1:
            return f"{count} {name}{'' if count == 1 else 's'} ago"
    return "just now"


def _order(item: HubItem) -> tuple[bool, float, str, str]:
    stamp = item.updated_at or _EPOCH
    return (not item.running, -stamp.timestamp(), item.effort, item.subject)


def build_hub(snapshot: Snapshot, now: datetime) -> HubView:
    phases: list[HubItem] = []
    needs: list[HubItem] = []
    for effort in snapshot.efforts:
        if effort.finished or effort.dormant:
            continue
        for phase in effort.phases:
            if phase.state != "in_progress":
                continue
            running = bool(phase.in_progress)
            progress = build_progress(phase, effort.tasks, effort.needs_you)
            phases.append(
                HubItem(
                    kind="phase",
                    effort=effort.effort,
                    subject=phase.subject,
                    title=phase.title,
                    reason="Running now"
                    if running
                    else f"Updated {relative_time(phase.updated_at, now)}",
                    running=running,
                    updated_at=phase.updated_at,
                    href=f"#/phase/{effort.effort}/{phase.subject}",
                    area="",
                    step=progress.current,
                    progress=progress,
                )
            )
        for need in effort.needs_you:
            if need.status != "open":
                continue
            needs.append(
                HubItem(
                    kind="needs",
                    effort=effort.effort,
                    subject=need.id,
                    title=need.text,
                    reason=f"Needs you · updated {relative_time(need.updated_at, now)}",
                    running=False,
                    updated_at=need.updated_at,
                    href=f"#/needs/{effort.effort}/{need.id}",
                    area="",
                )
            )
    needs.sort(key=_order)
    return HubView(
        work_next=needs[:WORK_NEXT_LIMIT],
        needs_you=needs,
        active_phases=sorted(phases, key=_order),
        generated_at=now,
    )
