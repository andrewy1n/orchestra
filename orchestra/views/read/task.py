"""Task rows, task detail, and the check-run views they carry."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime

import orchestra.views.read.store as store
from orchestra.canon.check_run import read_check_run, read_check_runs
from orchestra.canon.lifecycle import is_inactive
from orchestra.canon.project import Project
from orchestra.canon.sections import body_section_ci
from orchestra.canon.types import Record
from orchestra.conductor.tasks.assignment import (
    ASSIGNMENT,
    assignments_of,
    referenced_assignment,
    referenced_work_item,
    task_assignment,
)
from orchestra.conductor.tasks.task_detail import (
    ASSIGNMENT_AMENDMENT_TYPE,
    EXECUTION_REPORT_TYPE,
    RELATED_KINDS,
    ReportFacts,
    assignment_executor,
    related_text,
    report_facts,
    timeline_entries,
)
from orchestra.config.project_config import (
    DEFAULT_EXECUTOR_SETTINGS,
    ExecutorSettings,
    executor_settings_at,
)
from orchestra.score.facts.detail_facts import ACCEPTANCE_TYPE, WORK_ITEM_TYPE
from orchestra.score.facts.work_item_facts import (
    executor_task,
    task_plan,
    work_item_facts,
    work_item_status,
)
from orchestra.score.lookups import (
    WorkItemOwners,
    dependencies,
    record_order,
    records_by_prefix,
    work_item_owners,
)
from orchestra.score.planning.acceptance import read_acceptance
from orchestra.score.planning.effort import record_effort
from orchestra.score.planning.executor import task_executor
from orchestra.score.planning.work_item import read_work_item
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE
from orchestra.views.read.records import (
    derived_values,
    list_records,
    recorded_at,
)
from orchestra.views.read.store import ModelError

TASK_ORDER = ("running", "ready", "waiting", "done", "withdrawn")
DEFAULT_RETRY_MAX_REDISPATCHES = 2


@dataclass(frozen=True)
class TaskRow:
    id: str
    subject: str
    title: str
    phase: str
    assignee: str
    wave: int | None
    status: str
    waits_on: tuple[str, ...] = ()
    # Outbound dependency task record ids (for web graph edges).
    depends_on: tuple[str, ...] = ()
    running_since: datetime | None = None
    size: str = ""
    estimate_minutes: int | None = None
    executor: str = "subagent"
    last_record_at: datetime | None = None
    attempts: int = 0
    retry_budget: int = DEFAULT_RETRY_MAX_REDISPATCHES
    write_root: str = ""
    profile: str = ""
    needs: tuple[str, ...] = ()
    touches: tuple[str, ...] = ()
    requirements: tuple[str, ...] = ()
    runner: str = ""
    model: str = ""
    tokens_total: int | None = None
    cost_usd: float | None = None
    job_duration_s: float | None = None
    pool: tuple[str, ...] = ()
    policy: str = ""
    dropped: tuple[str, ...] = ()
    tier_moves: tuple[str, ...] = ()


@dataclass(frozen=True)
class LinkedTask:
    id: str
    subject: str
    title: str
    status: str


@dataclass(frozen=True)
class CheckRun:
    id: str
    result: str
    method: str
    signed_by: str
    revision: str
    recorded_at: datetime
    evidence_kind: str = ""


@dataclass(frozen=True)
class AcceptanceRow:
    id: str
    subject: str
    criterion: str
    method: str
    verify_command: str
    check: CheckRun | None


@dataclass(frozen=True)
class TimelineEvent:
    kind: str
    id: str
    recorded_at: datetime
    summary: str
    body: str
    revision: str = ""


@dataclass(frozen=True)
class RelatedRecord:
    kind: str
    id: str
    subject: str
    text: str


@dataclass(frozen=True)
class AgentAssignment:
    id: str
    subject: str
    recorded_at: datetime
    executor: str
    orientation: str
    body: str


@dataclass(frozen=True)
class AgentAmendment:
    id: str
    recorded_at: datetime
    correction: str


@dataclass(frozen=True)
class AgentReport:
    id: str
    recorded_at: datetime
    result: str
    verdict: str
    body: str
    runner: str = ""
    model: str = ""
    tokens_total: int | None = None
    cost_usd: float | None = None
    job_duration_s: float | None = None
    pool: tuple[str, ...] = ()
    policy: str = ""
    dropped: tuple[str, ...] = ()
    tier_moves: tuple[str, ...] = ()


@dataclass(frozen=True)
class AgentWork:
    assignment: AgentAssignment
    amendments: tuple[AgentAmendment, ...]
    report: AgentReport | None


@dataclass(frozen=True)
class TaskDetail:
    id: str
    subject: str
    effort: str
    title: str
    status: str
    phase: str
    wave: int | None
    assignee: str
    body: str
    depends_on: list[LinkedTask]
    blocks: list[LinkedTask]
    acceptances: list[AcceptanceRow]
    timeline: list[TimelineEvent]
    related: list[RelatedRecord]
    running_since: datetime | None = None
    requirements: tuple[str, ...] = ()
    decisions: tuple[str, ...] = ()
    size: str = ""
    estimate_minutes: int | None = None
    executor: str = "subagent"
    agent_work: tuple[AgentWork, ...] = ()
    write_root: str = ""
    profile: str = ""
    needs: tuple[str, ...] = ()
    touches: tuple[str, ...] = ()
    runner: str = ""
    model: str = ""
    tokens_total: int | None = None
    cost_usd: float | None = None
    job_duration_s: float | None = None
    pool: tuple[str, ...] = ()
    policy: str = ""
    dropped: tuple[str, ...] = ()
    tier_moves: tuple[str, ...] = ()


def _without_section(body: str, heading: str) -> str:
    """Body with one ## heading section removed; other text kept as stored."""
    kept: list[str] = []
    skipping = False
    target = heading.strip().lower()
    for line in (body or "").splitlines():
        if line.startswith("## "):
            skipping = line[3:].strip().lower() == target
            if skipping:
                continue
        if not skipping:
            kept.append(line)
    return "\n".join(kept).strip()


def check_from(record: Record) -> CheckRun:
    facts = read_check_run(record)
    return CheckRun(
        facts.id,
        facts.result,
        facts.method,
        facts.signed_by,
        facts.revision,
        recorded_at(record),
        facts.evidence_kind or "",
    )


def run_fact_int(body: str, name: str, default: int) -> int:
    for line in (body or "").splitlines():
        if name not in line:
            continue
        _, _, rest = line.partition(name)
        rest = rest.lstrip(" \t:")
        token = rest.split()[0] if rest.split() else ""
        token = token.rstrip(".,;")
        if token.isdigit():
            return int(token)
    return default


def retry_max_redispatches(body: str) -> int:
    """Per-task re-dispatch budget from phase run facts, or the default of 2."""
    return run_fact_int(body, "retry_max_redispatches", DEFAULT_RETRY_MAX_REDISPATCHES)


def configured_executor_settings(target: Project) -> ExecutorSettings:
    return executor_settings_at(target.project_root)


def assigned_to(record: Record, assignments: list[Record]) -> tuple[str, str]:
    found = task_assignment(record, assignments)
    if found is None:
        return "", ""
    return found.assignee or "", found.write_root or ""


def _assigned_at(assignments: list[Record], record: Record) -> datetime | None:
    stamps = [recorded_at(a) for a in _task_assignments(assignments, record)]
    if stamps:
        return max(stamps)
    return recorded_at(record) if any(assigned_to(record, [])) else None


def _task_assignments(assignments: list[Record], record: Record) -> list[Record]:
    return assignments_of(record, assignments)


@dataclass(frozen=True)
class _References:
    groups: Mapping[str, list[Record]]
    positions: Mapping[str, int]

    def matching(self, names: Iterable[str]) -> list[Record]:
        return sorted(
            (record for name in names if name for record in self.groups.get(name, ())),
            key=lambda record: self.positions[record["id"]],
        )


def _by_reference(records: list[Record], reference: Callable[[Record], str | None]) -> _References:
    grouped: dict[str, list[Record]] = {}
    positions: dict[str, int] = {}
    for index, record in enumerate(records):
        if (name := reference(record)) is not None:
            grouped.setdefault(name, []).append(record)
            positions[record["id"]] = index
    return _References(grouped, positions)


def _last_record_at(
    record: Record,
    assignments: list[Record],
    amendments: _References,
    reports: _References,
    checks: dict[str, list[Record]],
    owners: WorkItemOwners,
) -> datetime | None:
    """Latest assignment / amendment / execution-report / check-run stamp for a running task."""
    names = {record["id"], record["subject"]}
    stamps = [recorded_at(a) for a in assignments]
    assignment_names = names | {a["id"] for a in assignments} | {a["subject"] for a in assignments}
    stamps.extend(recorded_at(amendment) for amendment in amendments.matching(assignment_names))
    stamps.extend(recorded_at(report) for report in reports.matching(names))
    stamps.extend(
        recorded_at(c) for c in checks.get(record["subject"], ()) if belongs(c, record, owners)
    )
    return max(stamps, default=None)


_NO_REPORT = ReportFacts(result="", verdict="", revision="")


def _latest_report_facts(reports: list[Record]) -> ReportFacts:
    return report_facts(max(reports, key=record_order)) if reports else _NO_REPORT


def task_rows(
    records: list[Record],
    assignments: list[Record] | None = None,
    amendments: list[Record] | None = None,
    reports: list[Record] | None = None,
    checks: list[Record] | None = None,
    phases: list[Record] | None = None,
    *,
    settings: ExecutorSettings = DEFAULT_EXECUTOR_SETTINGS,
    catalog: store.Catalog | None = None,
) -> list[TaskRow]:
    by_subject = {record["subject"]: record for record in sorted(records, key=recorded_at)}
    running = any(record["lifecycle_state"] == "in_progress" for record in records)
    if catalog is not None:
        fields = catalog.prepared.by_field
        positions = catalog.prepared.positions
        assignment_index = _References(fields.get((ASSIGNMENT, "work_item"), {}), positions)
        amendment_index = _References(
            fields.get((ASSIGNMENT_AMENDMENT_TYPE, "assignment"), {}), positions
        )
        report_index = _References(fields.get((EXECUTION_REPORT_TYPE, "work_item"), {}), positions)
    else:
        assignment_index = _by_reference(assignments or [], referenced_work_item)
        amendment_index = _by_reference(amendments or [] if running else [], referenced_assignment)
        report_index = _by_reference(reports or [], referenced_work_item)
    if running and catalog is not None:
        effort = read_work_item(records[0]).effort
        check_index = catalog.prepared.checks_by_effort_prefix.get(effort, {})
        owners = catalog.prepared.owners_by_effort.get(effort)
    else:
        check_index = records_by_prefix(checks or []) if running else {}
        owners = work_item_owners(records) if running else None
    budgets = {
        phase["subject"]: retry_max_redispatches(phase.get("body") or "")
        for phase in (phases or [])
    }
    wave_members: dict[tuple[str | None, int | None], list[Record]] = {}
    for item in records:
        if item.get("lifecycle_state") == "planned":
            wave = derived_values(item).get("wave")
            if type(wave) is not int:
                continue
            wave_members.setdefault((task_plan(item).phase, wave), []).append(item)
    rows: list[TaskRow] = []
    for record in records:
        status = work_item_status(record)
        if status is None:
            continue
        plan = task_plan(record)
        depends_on = [by_subject[ref] for ref in dependencies(record) if ref in by_subject]
        own_assignments = assignment_index.matching({record["id"], record["subject"]})
        assignee, write_root = assigned_to(record, own_assignments)
        running_since = _assigned_at(own_assignments, record) if status == "running" else None
        last_record_at = (
            _last_record_at(
                record, own_assignments, amendment_index, report_index, check_index, owners
            )
            if running_since is not None and owners is not None
            else None
        )
        latest = _latest_report_facts(report_index.matching({record["id"], record["subject"]}))
        phase = plan.phase
        task_facts = executor_task(record)
        if status in ("running", "done") and assignee in ("inline", "subagent"):
            task_facts = replace(task_facts, assignee=assignee)
        wave = derived_values(record).get("wave")
        wave_task_records = wave_members.get((phase, wave), []) if type(wave) is int else []
        shown_phase = "" if phase is None else phase
        rows.append(
            TaskRow(
                id=record["id"],
                subject=record["subject"],
                title=plan.title,
                phase=shown_phase,
                assignee=assignee,
                write_root=write_root,
                wave=derived_values(record).get("wave"),
                status=status,
                waits_on=tuple(
                    dep["subject"] for dep in depends_on if dep["lifecycle_state"] != "done"
                ),
                depends_on=tuple(dep["id"] for dep in depends_on),
                running_since=running_since,
                size=plan.size,
                estimate_minutes=plan.estimate_minutes,
                executor=task_executor(
                    task_facts,
                    [executor_task(member) for member in wave_task_records] or [task_facts],
                    small_wave_budget_minutes=settings.small_wave_budget_minutes,
                    lone_task_inline_minutes=settings.lone_task_inline_minutes,
                ),
                last_record_at=last_record_at,
                attempts=plan.attempts,
                retry_budget=budgets.get(shown_phase, DEFAULT_RETRY_MAX_REDISPATCHES),
                profile=plan.profile,
                needs=plan.needs,
                touches=plan.touches,
                requirements=work_item_facts(record).requirements,
                runner=latest.runner,
                model=latest.model,
                tokens_total=latest.tokens_total,
                cost_usd=latest.cost_usd,
                job_duration_s=latest.job_duration_s,
                pool=latest.pool,
                policy=latest.policy,
                dropped=latest.dropped,
                tier_moves=latest.tier_moves,
            )
        )
    rows.sort(
        key=lambda row: (
            TASK_ORDER.index(row.status),
            row.wave if row.wave is not None else 0,
            row.subject,
        )
    )
    return rows


def _linked(ids: list[str], rows: dict[str, TaskRow]) -> list[LinkedTask]:
    return [
        LinkedTask(row.id, row.subject, row.title, row.status) for i in ids if (row := rows.get(i))
    ]


def belongs(record: Record, task: Record, work_items: list[Record] | WorkItemOwners) -> bool:
    owners = work_items if isinstance(work_items, WorkItemOwners) else work_item_owners(work_items)
    if not owners.owns(record["subject"], task):
        return False
    effort = record_effort(task) or ""
    own = record_effort(record)
    return own is None or own == effort


def latest_checks(checks: list[Record]) -> dict[str, CheckRun]:
    latest: dict[str, CheckRun] = {}
    runs = read_check_runs(checks)
    for run in sorted(runs, key=lambda run: record_order(run.record)):
        if is_inactive(run.record["lifecycle_state"]):
            continue
        latest[run.criterion_id] = check_from(run.record)
    return latest


def _timeline(
    assignments: list[Record],
    amendments: list[Record],
    reports: list[Record],
    checks: list[Record],
) -> list[TimelineEvent]:
    timeline = [
        TimelineEvent(
            entry.kind,
            entry.record["id"],
            recorded_at(entry.record),
            entry.summary,
            entry.record.get("body") or "",
            entry.revision,
        )
        for entry in timeline_entries(assignments, amendments, reports, checks)
    ]
    timeline.sort(key=lambda event: event.recorded_at)
    return timeline


def _amendments_for(
    assignment: Record,
    amendments: list[Record],
) -> list[Record]:
    keys = {assignment["id"], assignment["subject"]}
    matched = [record for record in amendments if referenced_assignment(record) in keys]
    matched.sort(key=recorded_at)
    return matched


def _report_for(
    assignment: Record,
    reports: list[Record],
) -> Record | None:
    keys = {assignment["id"], assignment["subject"]}
    matched = [record for record in reports if referenced_assignment(record) in keys]
    return max(matched, key=recorded_at) if matched else None


def _agent_work(
    assignments: list[Record],
    amendments: list[Record],
    reports: list[Record],
) -> tuple[AgentWork, ...]:
    """Group assignment bodies, amendments by payload.assignment, and reports; newest first."""
    works: list[AgentWork] = []
    for record in sorted(assignments, key=recorded_at, reverse=True):
        body = record.get("body") or ""
        assignment = AgentAssignment(
            id=record["id"],
            subject=record["subject"],
            recorded_at=recorded_at(record),
            executor=assignment_executor(record),
            orientation=body_section_ci(body, "Orientation"),
            body=_without_section(body, "Orientation"),
        )
        amend_rows = tuple(
            AgentAmendment(
                record_a["id"],
                recorded_at(record_a),
                body_section_ci(record_a.get("body") or "", "Correction"),
            )
            for record_a in _amendments_for(record, amendments)
        )
        report_record = _report_for(record, reports)
        report = None
        if report_record is not None:
            facts = report_facts(report_record)
            report = AgentReport(
                id=report_record["id"],
                recorded_at=recorded_at(report_record),
                result=facts.result,
                verdict=facts.verdict,
                body=report_record.get("body") or "",
                runner=facts.runner,
                model=facts.model,
                tokens_total=facts.tokens_total,
                cost_usd=facts.cost_usd,
                job_duration_s=facts.job_duration_s,
                pool=facts.pool,
                policy=facts.policy,
                dropped=facts.dropped,
                tier_moves=facts.tier_moves,
            )
        works.append(AgentWork(assignment, amend_rows, report))
    return tuple(works)


def _acceptance_row(record: Record, check: CheckRun | None) -> AcceptanceRow:
    facts = read_acceptance(record)
    return AcceptanceRow(
        facts.id,
        facts.subject,
        facts.criteria or "",
        facts.method,
        facts.verify_command,
        check,
    )


def load_task_detail(target: Project, work_item_id: str) -> TaskDetail:
    """Load one task's records with four CLI calls.

    `get` yields the subject, effort, body, and outbound depends_on; one `list --subject --full`
    yields every record for the slug; one work-item `list` for the effort names linked tasks.
    """
    item = store.get_record(target, work_item_id, WORK_ITEM_TYPE)
    if "subject" not in item:
        raise ModelError(f"get {WORK_ITEM_TYPE} {work_item_id} returned unreadable output")
    slug = item["subject"]
    facts = work_item_facts(item)
    plan = task_plan(item)
    effort = facts.scope.effort or ""
    records = store.list_records(target, subject=slug)
    efforts = [
        record
        for record in store.list_records(target, WORK_ITEM_TYPE)
        if record_effort(record) == effort
    ]
    effort_assignments = list_records(target, ASSIGNMENT)
    settings = configured_executor_settings(target)
    rows = {
        row.id: row
        for row in task_rows(
            efforts,
            effort_assignments,
            settings=settings,
        )
    }
    by_subject = {row.subject: row for row in rows.values()}
    mine = next((r for r in records if r["id"] == work_item_id), item)
    owners = work_item_owners(
        [
            item,
            *(r for r in records if r["record_type"] == WORK_ITEM_TYPE and r["id"] != work_item_id),
        ]
    )
    names = {work_item_id, slug}
    of_type: dict[str, list[Record]] = {}
    for record in records:
        if record["id"] != work_item_id and belongs(record, item, owners):
            of_type.setdefault(record["record_type"], []).append(record)
    assignments = [r for r in of_type.get(ASSIGNMENT, []) if referenced_work_item(r) in names]
    assignment_names = names | {r["id"] for r in assignments} | {r["subject"] for r in assignments}
    amendments = [
        r
        for r in of_type.get(ASSIGNMENT_AMENDMENT_TYPE, [])
        if referenced_assignment(r) in assignment_names
    ]
    reports = [
        r for r in of_type.get(EXECUTION_REPORT_TYPE, []) if referenced_work_item(r) in names
    ]
    latest_report = _latest_report_facts(reports)
    checks = of_type.get(CHECK_RUN_TYPE, [])
    latest = latest_checks(checks)
    acceptances = [
        _acceptance_row(r, latest.get(r["id"]))
        for r in sorted(of_type.get(ACCEPTANCE_TYPE, []), key=recorded_at)
    ]
    related = [
        RelatedRecord(kind, r["id"], r["subject"], related_text(r))
        for record_type, kind in RELATED_KINDS.items()
        for r in of_type.get(record_type, [])
    ]
    status = work_item_status(mine) or mine["lifecycle_state"]
    assignee, write_root = assigned_to(item, assignments)
    row = rows.get(work_item_id)
    task_facts = executor_task(item)
    executor = (
        row.executor
        if row is not None
        else task_executor(
            task_facts,
            [task_facts],
            small_wave_budget_minutes=settings.small_wave_budget_minutes,
            lone_task_inline_minutes=settings.lone_task_inline_minutes,
        )
    )
    return TaskDetail(
        id=work_item_id,
        subject=slug,
        effort=effort,
        title=plan.title,
        status=status,
        phase=facts.scope.phase or "",
        wave=derived_values(mine).get("wave"),
        assignee=assignee,
        write_root=write_root,
        body=item.get("body") or "",
        depends_on=_linked(
            [by_subject[ref].id for ref in dependencies(item) if ref in by_subject], rows
        ),
        blocks=_linked(
            (derived_values(mine).get("referenced_by") or {}).get("depends_on", []), rows
        ),
        acceptances=acceptances,
        timeline=_timeline(assignments, amendments, reports, checks),
        related=related,
        running_since=_assigned_at(assignments, mine) if status == "running" else None,
        requirements=facts.requirements,
        decisions=facts.decisions,
        size=plan.size,
        estimate_minutes=plan.estimate_minutes,
        executor=executor,
        agent_work=_agent_work(assignments, amendments, reports),
        profile=plan.profile,
        needs=plan.needs,
        touches=plan.touches,
        runner=latest_report.runner,
        model=latest_report.model,
        tokens_total=latest_report.tokens_total,
        cost_usd=latest_report.cost_usd,
        job_duration_s=latest_report.job_duration_s,
        pool=latest_report.pool,
        policy=latest_report.policy,
        dropped=latest_report.dropped,
        tier_moves=latest_report.tier_moves,
    )
