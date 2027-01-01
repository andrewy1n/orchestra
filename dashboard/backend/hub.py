from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from dashboard.backend.progress import Progress, build_progress, phase_members, requirement_states
from orchestra.canon.sections import body_section
from orchestra.conductor.phases.progress.attention import NeedsYouItem
from orchestra.tools.hash_route import hash_route
from orchestra.views.read.phase import (
    MilestoneDelivery,
    PhaseRow,
    PlannedMilestone,
)
from orchestra.views.read.snapshot import EffortView, PhaseOrigin, Snapshot

WORK_NEXT_LIMIT = 5
_EPOCH = datetime.min.replace(tzinfo=UTC)
_UNITS = (
    ("day", timedelta(days=1)),
    ("hour", timedelta(hours=1)),
    ("minute", timedelta(minutes=1)),
)


@dataclass(frozen=True)
class PreviewRequirement:
    id: str
    text: str
    met: bool


@dataclass(frozen=True)
class PreviewTask:
    subject: str
    title: str
    status: str
    wave: int | None
    model: str
    attempts: int
    running_since: datetime | None


@dataclass(frozen=True)
class PhasePreview:
    goal: str
    phases_done: int
    phases_total: int
    problem: str
    requirements: tuple[PreviewRequirement, ...]
    tasks: tuple[PreviewTask, ...]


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
    area_title: str
    effort_kind: str
    preview: PhasePreview
    step: str = ""
    progress: Progress | None = None
    origins: list[PhaseOrigin] = field(default_factory=list)


@dataclass
class HubView:
    work_next: list[NeedsYouItem] = field(default_factory=list[NeedsYouItem])
    needs_you: list[NeedsYouItem] = field(default_factory=list[NeedsYouItem])
    active_phases: list[HubItem] = field(default_factory=list)
    milestone_deliveries: list[MilestoneDelivery] = field(default_factory=list[MilestoneDelivery])
    planned_milestones: list[PlannedMilestone] = field(default_factory=list[PlannedMilestone])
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


def _need_order(item: NeedsYouItem) -> tuple[float, str, str]:
    stamp = item.updated_at or _EPOCH
    return (-stamp.timestamp(), item.effort, item.id)


def _preview(effort: EffortView, phase: PhaseRow) -> PhasePreview:
    rows = phase.evidence.requirements if phase.evidence else ()
    texts = {
        **{row.id: row.text for row in rows},
        **effort.requirement_texts.get(phase.subject, {}),
    }
    members = sorted(
        phase_members(phase, effort.tasks),
        key=lambda task: (task.wave is None, task.wave or 0, task.subject),
    )
    return PhasePreview(
        goal=effort.goal,
        phases_done=effort.phases_done,
        phases_total=effort.phases_total,
        problem=body_section(phase.body, "Problem"),
        requirements=tuple(
            PreviewRequirement(requirement, texts.get(requirement, ""), met)
            for requirement, met in requirement_states(phase)
        ),
        tasks=tuple(
            PreviewTask(
                task.subject,
                task.title,
                task.status,
                task.wave,
                task.model,
                task.attempts,
                task.running_since,
            )
            for task in members
        ),
    )


def build_hub(snapshot: Snapshot, now: datetime) -> HubView:
    phases: list[HubItem] = []
    needs = list(snapshot.project_needs)
    for effort in snapshot.efforts:
        needs.extend(effort.needs_you)
        if effort.finished or effort.dormant:
            continue
        area_title = effort.area_title if effort.area else "Unassigned"
        for phase in effort.phases:
            if phase.state != "in_progress":
                continue
            progress = build_progress(phase, effort.tasks, effort.needs_you)
            stopped = any(
                need.kind == "run-stopped" and need.phase == phase.subject
                for need in effort.needs_you
            )
            live = phase.subject in snapshot.live_phases
            running = live or (progress.tasks.running > 0 and not stopped)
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
                    href=hash_route("phase", effort.effort, phase.subject),
                    area=effort.area,
                    area_title=area_title,
                    effort_kind=effort.kind,
                    step=progress.current,
                    progress=progress,
                    preview=_preview(effort, phase),
                    origins=snapshot.origins.get((effort.effort, phase.subject), []),
                )
            )
    needs = [
        item
        for item in needs
        if item.kind != "draft-pr-blockers" or item.phase not in snapshot.live_phases
    ]
    signing = {(item.effort, item.phase) for item in needs if item.kind == "repair-sign-off"}
    needs = [
        item
        for item in needs
        if item.kind != "pr-awaiting-merge" or (item.effort, item.phase) not in signing
    ]
    auto_phases = {
        (delivery.effort, phase.subject)
        for delivery in snapshot.milestone_deliveries
        if delivery.state == "running" and delivery.slug in snapshot.auto_milestones
        for phase in delivery.phases
    }
    needs = [
        item
        for item in needs
        if item.kind not in ("pr-awaiting-merge", "merged-awaiting-close")
        or (item.effort, item.phase) not in auto_phases
    ]
    needs.sort(key=_need_order)
    return HubView(
        work_next=needs[:WORK_NEXT_LIMIT],
        needs_you=needs,
        active_phases=sorted(phases, key=_order),
        milestone_deliveries=list(snapshot.milestone_deliveries),
        planned_milestones=list(snapshot.planned_milestones),
        generated_at=now,
    )
