"""Phase progress stages for the hub cards."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from orchestra.canon.lifecycle import is_inactive
from orchestra.conductor.phases.progress.attention import NeedsYouItem
from orchestra.conductor.phases.progress.phase_progress import (
    PhasePullRequest,
    unavailable_progress,
)
from orchestra.conductor.verification.requirements import is_verified
from orchestra.views.read.phase import PhaseRow
from orchestra.views.read.task import TaskRow, run_fact_int

BLOCKER_LIMIT = 2
DEFAULT_FIX_TASK_LIMIT = 3


@dataclass(frozen=True)
class Stage:
    id: str
    state: str


@dataclass(frozen=True)
class TaskProgress:
    done: int
    running: int
    remaining: int
    total: int
    wave: int | None
    label: str


@dataclass(frozen=True)
class RequirementProgress:
    proven: int
    total: int
    label: str


@dataclass(frozen=True)
class RepairProgress:
    used: int
    limit: int
    label: str


@dataclass(frozen=True)
class BlockerSummary:
    shown: tuple[str, ...]
    more: int
    text: str
    items: tuple[str, ...]


@dataclass(frozen=True)
class Progress:
    weight: str
    current: str
    reason: str
    stages: tuple[Stage, ...]
    tasks: TaskProgress
    requirements: RequirementProgress
    repairs: RepairProgress | None
    blockers: BlockerSummary
    available: bool
    pull_request: PhasePullRequest | None = None


def _blocker_summary(blockers: list[str]) -> BlockerSummary:
    shown = tuple(blockers[:BLOCKER_LIMIT])
    more = len(blockers) - len(shown)
    if not blockers:
        return BlockerSummary((), 0, "No blockers recorded", ())
    text = "; ".join(shown) + (f" +{more} more" if more else "")
    return BlockerSummary(shown, more, text, tuple(blockers))


def requirement_states(phase: PhaseRow) -> list[tuple[str, bool]]:
    surface = phase.progress
    if surface and surface.requirements:
        return [(row.requirement, row.status == "proven") for row in surface.requirements]
    rows = phase.evidence.requirements if phase.evidence else ()
    return [(row.id, is_verified(row.status)) for row in rows]


def phase_members(phase: PhaseRow, tasks: Sequence[TaskRow]) -> list[TaskRow]:
    return [t for t in tasks if t.phase == phase.subject and not is_inactive(t.status)]


def build_progress(
    phase: PhaseRow,
    tasks: Sequence[TaskRow],
    needs: Sequence[NeedsYouItem],
) -> Progress:
    members = phase_members(phase, tasks)
    running = sum(1 for t in members if t.status == "running")
    unfinished_waves = [
        t.wave
        for t in members
        if t.status != "done" and not is_inactive(t.status) and t.wave is not None
    ]
    wave = min(unfinished_waves) if unfinished_waves else None
    if phase.total == 0:
        label = "no tasks yet"
    else:
        label = f"{phase.done} of {phase.total} done"
        if wave is not None:
            label += f", wave {wave}"
    task_progress = TaskProgress(
        done=phase.done,
        running=running,
        remaining=phase.total - phase.done - running,
        total=phase.total,
        wave=wave,
        label=label,
    )

    evidence = phase.evidence
    surface = phase.progress or unavailable_progress("progress unavailable")
    states = requirement_states(phase)
    proven = sum(1 for _, met in states if met)
    requirements = RequirementProgress(
        proven,
        len(states),
        f"{proven} of {len(states)} proven" if states else "no requirements",
    )

    fix_tasks = sum(1 for t in members if t.subject.startswith("fix-"))
    repairs = None
    if fix_tasks or any(t.attempts > 0 for t in members):
        limit = run_fact_int(phase.body, "retry_max_fix_tasks", DEFAULT_FIX_TASK_LIMIT)
        repairs = RepairProgress(fix_tasks, limit, f"{fix_tasks} of {limit} fix tasks used")

    weight = evidence.weight if evidence else "full"
    blockers = [
        detail
        for need in needs
        if need.kind in ("draft-pr-blockers", "run-stopped") and need.phase == phase.subject
        for detail in (need.details if need.details is not None else (need.text,))
    ]
    if surface.blocked_by:
        blockers.append(surface.reason)

    return Progress(
        weight=weight,
        current=surface.current or "",
        reason=surface.reason,
        stages=tuple(Stage(state.stage, state.status) for state in surface.stages),
        tasks=task_progress,
        requirements=requirements,
        repairs=repairs,
        blockers=_blocker_summary(list(dict.fromkeys(blockers))),
        available=any(stage.status != "unknown" for stage in surface.stages),
        pull_request=surface.pull_request,
    )
