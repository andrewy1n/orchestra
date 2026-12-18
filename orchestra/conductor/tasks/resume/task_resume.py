from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon import record_payload
from orchestra.canon.lifecycle import is_superseded
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.landing.landing import LandingPlaceError, phase_place
from orchestra.conductor.verification.evidence import head_evidence
from orchestra.score.lookups import active_acceptances, owning_work_item, record_order
from orchestra.score.planning.phase import current_phase_model
from orchestra.score.planning.work_item import read_work_item
from orchestra.tools import Git
from orchestra.tools.errors import ToolError
from orchestra.tools.lsof import Lsof

ProcessLister = Callable[[Path], list[str]]
_DO_NOT_RESUME = "; do not resume"


class ResumeError(ValueError):
    pass


@dataclass(frozen=True)
class ResumeReport:
    task: str
    worktree: str
    step: str
    commits_ahead: int
    dirty: bool
    pending_acceptances: tuple[str, ...]


def holders(worktree: Path) -> list[str]:
    return Lsof(worktree.parent).holders(worktree)


def _work_item(project: Project, task: str) -> Record:
    items = [
        record
        for record in project.list("score:work-item")
        if record["subject"] == task and not is_superseded(record["lifecycle_state"])
    ]
    if not items:
        raise ResumeError(f"work-item {task!r} not found")
    item = max(items, key=record_order)
    if item["lifecycle_state"] != "in_progress":
        raise ResumeError(f"task {task!r} must be in_progress to resume")
    return item


def _text(record: Record, key: str) -> str:
    value = record_payload(record).get(key)
    return value if isinstance(value, str) else ""


def _pending(project: Project, task: str, head: str) -> tuple[str, ...]:
    records = project.records()
    index = head_evidence.EvidenceIndex(records)
    items = [
        record
        for record in records
        if record["record_type"] == "score:work-item"
        and not is_superseded(record["lifecycle_state"])
    ]
    return tuple(
        acceptance.id
        for acceptance in active_acceptances(project.list("score:acceptance"))
        if _owner(acceptance.subject, items) == task
        and not head_evidence.acceptance_runner_at_head(index, acceptance.record, head).holds
    )


def _owner(subject: str, items: list[Record]) -> str | None:
    owner = owning_work_item(subject, items)
    return owner["subject"] if owner is not None else None


def resume(project: Project, task: str, *, list_processes: ProcessLister = holders) -> ResumeReport:
    item = read_work_item(_work_item(project, task))
    worktree = item.write_root
    if not worktree:
        raise ResumeError(f"task {task!r} has no write_root")
    path = Path(worktree)
    dispatch_id = item.dispatch_id
    if not dispatch_id:
        raise ResumeError(
            f"task {task!r} has no dispatch id, so no dispatch can be proven inactive{_DO_NOT_RESUME}"
        )
    phase_slug = item.phase
    phase = current_phase_model(phase_slug, project.records()) if phase_slug else None
    if phase is None:
        raise ResumeError(f"task {task!r} has no known phase{_DO_NOT_RESUME}")
    reports = [
        report
        for report in project.list("conductor:execution-report")
        if report["subject"] == task and _text(report, "dispatch_id") == dispatch_id
    ]
    if reports:
        raise ResumeError(
            f"task {task!r} has an execution report for dispatch {dispatch_id}; "
            f"the executor finished{_DO_NOT_RESUME}"
        )
    try:
        running = list_processes(path)
    except (OSError, ToolError) as error:
        raise ResumeError(
            f"cannot prove the dispatch is inactive: {error}{_DO_NOT_RESUME}"
        ) from error
    if running:
        raise ResumeError(f"{', '.join(running)} holds the worktree {worktree}{_DO_NOT_RESUME}")
    git = Git(path)
    try:
        dirty = bool(git.status_porcelain().strip())
        head = git.head()
        base = phase_place(phase, git.primary_checkout()).branch
        ahead = int(git.text("rev-list", "--count", f"{base}..HEAD"))
    except LandingPlaceError:
        raise
    except (ToolError, ValueError) as error:
        raise ResumeError(f"cannot read the worktree {worktree}: {error}") from error
    pending = _pending(project, task, head)
    if dirty:
        step = "land"
    elif ahead == 0:
        step = "implement"
    elif pending:
        step = "check"
    else:
        step = "close"
    return ResumeReport(task, worktree, step, ahead, dirty, pending)
