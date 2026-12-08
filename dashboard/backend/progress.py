"""Phase progress stages for the hub cards."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from orchestra.conductor.phases.progress.attention import ATTENTION_ORDER, AttentionItem
from orchestra.conductor.phases.progress.phase_progress import (
    STAGES,
    PhasePullRequest,
    unavailable_progress,
)
from orchestra.conductor.verification.requirements import is_verified
from orchestra.views.read.phase import PhaseRow
from orchestra.views.read.snapshot import NeedsYouItem
from orchestra.views.read.task import TaskRow, run_fact_int

BLOCKER_LIMIT = 2
DEFAULT_FIX_TASK_LIMIT = 3
_FINISHED = ("done", "withdrawn")
_READY_TO_CLOSE = "ready-to-close"
_REASONED_FROM = STAGES.index("verify")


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


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _blocker_summary(blockers: list[str]) -> BlockerSummary:
    shown = tuple(blockers[:BLOCKER_LIMIT])
    more = len(blockers) - len(shown)
    if not blockers:
        return BlockerSummary((), 0, "Nothing blocks close", ())
    text = "; ".join(shown) + (f" +{more} more" if more else "")
    return BlockerSummary(shown, more, text, tuple(blockers))


def is_actionable_need(need: NeedsYouItem | AttentionItem) -> bool:
    if need.kind == "loop-route":
        return not is_verified(need.status)
    return need.status == "open" or (not need.status and need.kind in ATTENTION_ORDER)


def build_progress(
    phase: PhaseRow,
    tasks: Sequence[TaskRow],
    needs: Sequence[NeedsYouItem | AttentionItem],
) -> Progress:
    members = [t for t in tasks if t.phase == phase.subject and t.status != "withdrawn"]
    running = sum(1 for t in members if t.status == "running")
    unfinished_waves = [t.wave for t in members if t.status not in _FINISHED and t.wave is not None]
    wave = min(unfinished_waves) if unfinished_waves else None
    if phase.total == 0:
        label = "no tasks yet"
    else:
        label = f"{phase.done} of {phase.total} done"
        if wave is not None:
            label += f" · wave {wave}"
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
    if surface.requirements:
        statuses = [row.status for row in surface.requirements]
        proven = statuses.count("proven")
    else:
        statuses = [row.status for row in evidence.requirements] if evidence else []
        proven = sum(1 for status in statuses if is_verified(status))
    requirements = RequirementProgress(
        proven,
        len(statuses),
        f"{proven} of {len(statuses)} proven" if statuses else "no requirements",
    )

    fix_tasks = sum(1 for t in members if t.subject.startswith("fix-"))
    repairs = None
    if fix_tasks or any(t.attempts > 0 for t in members):
        limit = run_fact_int(phase.body, "retry_max_fix_tasks", DEFAULT_FIX_TASK_LIMIT)
        repairs = RepairProgress(fix_tasks, limit, f"{fix_tasks} of {limit} fix tasks used")

    weight = evidence.weight if evidence else "full"
    blockers = list(
        dict.fromkeys(
            need.text
            for need in needs
            if is_actionable_need(need)
            and (need.phase == phase.subject or (not need.phase and phase.state != "done"))
        )
    )
    if surface.blocked_by:
        blockers.append(surface.reason)
    open_tasks = sum(1 for t in members if t.status != "done")
    if open_tasks:
        blockers.append(f"{_plural(open_tasks, 'task')} not done")
    if len(statuses) - proven:
        blockers.append(f"{_plural(len(statuses) - proven, 'requirement')} not proven")
    if (
        not surface.blocked_by
        and surface.current is not None
        and STAGES.index(surface.current) >= _REASONED_FROM
        and surface.reason not in ("", _READY_TO_CLOSE)
    ):
        blockers.append(f"{surface.current}: {surface.reason}")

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
