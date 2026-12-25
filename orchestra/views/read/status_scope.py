"""Records `orchestra status` reads, and the lines it prints from them.

The command prints one line per open effort. Each line's counts come from
work items (running and ready) and from needs-you items. Needs-you items are
open phases' landings and blueprints. `--count` also reads open ideas and their
placements. Phase progress is not an input: status passes no pull-request
listing and no stopped runs, so those counts follow the landing and blueprint
records alone.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from orchestra.canon.derive import attach_derived_all, compute_derived
from orchestra.canon.lifecycle import OPEN_STAGED_STATES
from orchestra.canon.project import Project
from orchestra.canon.query import RecordQuery
from orchestra.canon.types import Record
from orchestra.composer.records import (
    IDEA,
    PLACEMENT,
    current_placements,
    home_area,
    open_ideas,
)
from orchestra.conductor.landing.landing import LANDING
from orchestra.conductor.phases.progress.attention import ideas_needs_items, needs_you_items
from orchestra.conductor.phases.progress.effort_status import effort_statuses
from orchestra.score.facts.detail_facts import PHASE_TYPE, WORK_ITEM_TYPE
from orchestra.score.facts.workspace_facts import MILESTONE_TYPE
from orchestra.score.lookups import current_phases, prepare_records
from orchestra.score.planning.blueprint import BLUEPRINT_TYPE
from orchestra.score.planning.effort import EFFORT, current_efforts
from orchestra.score.planning.work_item import readable_work_items
from orchestra.views.read.records import records_by_effort
from orchestra.views.read.shape import check_record_shapes
from orchestra.views.read.stages import refs_fingerprint
from orchestra.views.read.task import task_rows

_CORE_TYPES = (EFFORT, PHASE_TYPE, WORK_ITEM_TYPE, MILESTONE_TYPE)
_PROJECT_NEED_TYPES = (IDEA, PLACEMENT)


@dataclass(frozen=True)
class _EffortRow:
    effort: str
    running: int
    ready: int
    needs_you: int
    finished: bool


def status_lines(project: Project, now: datetime | None = None) -> list[str]:
    """One `effort: running N, ready N, needs-you N` line per open effort."""
    records = _scoped_records(project)
    _require_refs(project, records)
    return [_format(row) for row in _effort_rows(records, _clock(now))]


def status_count(project: Project, now: datetime | None = None) -> int:
    """Needs-you items across open efforts, plus untriaged ideas."""
    records = _scoped_records(project)
    _require_refs(project, records)
    rows = _effort_rows(records, _clock(now))
    return sum(row.needs_you for row in rows) + _project_need_count(project)


def _clock(now: datetime | None) -> datetime:
    return now if now is not None else datetime.now(timezone.utc)


def _require_refs(project: Project, records: list[Record]) -> None:
    refs_fingerprint(project, records, strict=True)


def _scoped_records(project: Project) -> list[Record]:
    selected = project.select_records(RecordQuery(record_types=_CORE_TYPES))
    checked = check_record_shapes(selected)
    core = readable_work_items(checked.usable)
    corrected = set(checked.corrected)
    extras: list[Record] = []
    for phase in current_phases(core).values():
        state = phase["lifecycle_state"]
        if state not in OPEN_STAGED_STATES:
            continue
        subject = phase["subject"]
        if not subject:
            continue
        extras.extend(_referenced(project, LANDING, "phase", subject, lifecycle_state="recorded"))
        if state == "planned":
            extras.extend(
                _referenced(project, BLUEPRINT_TYPE, "phase", subject, lifecycle_state="active")
            )
    if extras:
        extra_checked = check_record_shapes(extras)
        corrected.update(extra_checked.corrected)
        extras = readable_work_items(extra_checked.usable)
    records = [*core, *extras]
    derived = compute_derived(records, project.schemas())
    for record_id in corrected:
        derived.setdefault(record_id, {})["corrected"] = True
    return attach_derived_all(records, derived)


def _referenced(
    project: Project,
    record_type: str,
    field: str,
    subject: str,
    *,
    lifecycle_state: str,
) -> list[Record]:
    return project.select_records(
        RecordQuery(
            record_types=(record_type,),
            lifecycle_state=lifecycle_state,
            references=((field, subject),),
        )
    )


def _project_need_count(project: Project) -> int:
    records = project.select_records(
        RecordQuery(record_types=_PROJECT_NEED_TYPES, lifecycle_state="active")
    )
    ideas = [record for record in records if record["record_type"] == IDEA]
    placements = current_placements(
        [record for record in records if record["record_type"] == PLACEMENT]
    )
    untriaged = [
        idea.record
        for idea in open_ideas(ideas)
        if not home_area(idea, placements) or not idea.kind
    ]
    return len(ideas_needs_items(untriaged))


def _effort_rows(records: list[Record], now: datetime) -> list[_EffortRow]:
    with prepare_records(records):
        statuses = effort_statuses(records, now)
        goals = sorted(
            (effort for effort in current_efforts(records).values() if effort.status != "closed"),
            key=lambda effort: effort.subject,
        )
        work_items = records_by_effort(
            [record for record in records if record["record_type"] == WORK_ITEM_TYPE]
        )
        rows: list[_EffortRow] = []
        for goal in goals:
            effort = goal.subject
            tasks = task_rows(work_items.get(effort, []))
            rows.append(
                _EffortRow(
                    effort,
                    sum(task.status == "running" for task in tasks),
                    sum(task.status == "ready" for task in tasks),
                    len(
                        needs_you_items(
                            records,
                            effort,
                            pull_requests={},
                            gate_missing={},
                            branch_merged=(),
                            stopped_runs={},
                        )
                    ),
                    statuses[effort] == "finished",
                )
            )
    rows.sort(key=lambda row: row.finished)
    return rows


def _format(row: _EffortRow) -> str:
    return f"{row.effort}: running {row.running}, ready {row.ready}, needs-you {row.needs_you}"
