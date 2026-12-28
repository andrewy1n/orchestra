"""Markdown views rendered from canon records: handoff, plan, status, verification, brief."""

from __future__ import annotations

import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from orchestra.canon import record_payload
from orchestra.canon.check_run import read_check_run, readable_records
from orchestra.canon.field_values import field_value, integer_field, named_fields
from orchestra.canon.fields import optional_text_list, with_fields
from orchestra.canon.lifecycle import OPEN_STAGED_STATES
from orchestra.canon.project import Project
from orchestra.canon.project_config import (
    DEFAULT_EXECUTOR_SETTINGS,
    ExecutorSettings,
    executor_settings_at,
)
from orchestra.canon.sections import body_sections
from orchestra.canon.types import JsonValue, Record
from orchestra.composer.idea_facts import (
    AREA_TYPE,
    IDEA_TYPE,
    is_open_backlog_idea,
    is_roadmap_idea,
)
from orchestra.composer.records import (
    IDEA,
    ProductItem,
    current_placements,
    current_product,
    current_product_items,
    home_area,
    idea_state,
    is_retired_area,
    read_idea,
)
from orchestra.conductor.landing.landing import PROOF_PACKET, LandingPlaceError, phase_place
from orchestra.conductor.phases.progress.attention import (
    NeedsYouItem,
    gate_rows,
    needs_you_items,
)
from orchestra.conductor.phases.progress.effort_status import EffortStatus
from orchestra.conductor.phases.progress.effort_status import effort_statuses as _effort_statuses
from orchestra.conductor.phases.progress.phase_progress import PhaseProgress, count_phase_items
from orchestra.conductor.tasks.assignment import task_assignment
from orchestra.conductor.tasks.task_detail import ASSIGNMENT_AMENDMENT_TYPE
from orchestra.conductor.verification.requirements import RequirementIndex, requirement_status
from orchestra.conductor.verification.standing_constraints import (
    standing_constraint_status,
)
from orchestra.score.facts.detail_facts import (
    ACCEPTANCE_TYPE,
    DECISION_TYPE,
    PHASE_TYPE,
    WORK_ITEM_TYPE,
)
from orchestra.score.facts.view_facts import (
    CONSTRAINT_TYPE,
    EFFORT_TYPE,
    effort_of,
    in_effort,
    is_closed,
)
from orchestra.score.facts.work_item_facts import (
    decision_choice,
    executor_task,
    record_scope,
    work_item_facts,
)
from orchestra.score.facts.workspace_facts import DESIGN_TYPE
from orchestra.score.lookups import (
    corrected_ids,
    current_phase,
    current_phases,
    live_work_items,
    prepare_records,
    readable_acceptances,
    records_of_type,
)
from orchestra.score.planning.artifacts import (
    PinnedArtifact,
    load_verified_blueprint_artifacts,
    render_pinned_artifacts,
)
from orchestra.score.planning.blueprint import (
    Blueprint,
    current_blueprint,
    filter_contract_for_requirements,
)
from orchestra.score.planning.effort import current_efforts
from orchestra.score.planning.executor import task_executor
from orchestra.score.planning.milestone import latest_outcomes, open_milestones
from orchestra.score.planning.phase import current_phase_model
from orchestra.score.planning.phase_contract import parse_deviations
from orchestra.score.planning.repair import linked_repairs, repair_section
from orchestra.score.planning.requirements import phase_requirements, requirement_lines
from orchestra.score.planning.standing_constraint import (
    read_standing_constraint,
    render_standing_constraint,
)
from orchestra.score.planning.work_item import read_work_item, readable_work_items
from orchestra.score.workflow.workflow_blockers import (
    QUESTION_TYPE,
    HumanGate,
    HumanGateKind,
    human_gates,
)
from orchestra.tools.errors import OrchestraError
from orchestra.tools.git import Git
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE, FINDING_TYPE, OBSERVATION_TYPE
from orchestra.views.architecture import render_architecture_context_with_constraints

FAILING_RESULT_VALUES = frozenset({"fail", "failed", "error"})
SUPPRESSED_FIELDS = frozenset({"subject", "owner"})
RECENT_OUTCOMES = 3

Predicate = Callable[[Record], bool]


class ViewError(OrchestraError):
    pass


def _state(*states: str) -> Predicate:
    return lambda r: r.get("lifecycle_state") in states


def _all(*predicates: Predicate) -> Predicate:
    return lambda r: all(p(r) for p in predicates)


def _not_closed(record: Record) -> bool:
    return not is_closed(record)


def _not_retired_area(record: Record) -> bool:
    return not is_retired_area(record)


def _any(record: Record) -> bool:
    return True


@dataclass(frozen=True)
class Role:
    name: str
    record_type: str
    fields: tuple[str, ...]
    select: Predicate = _any
    own_group: bool = False
    gate: str | None = None


@dataclass(frozen=True)
class View:
    name: str
    title: str
    roles: tuple[Role, ...]
    group_by: str
    group_default: str | None = None
    order_by: str | None = None
    show_lifecycle_state: bool = False
    show_derived: tuple[str, ...] = ()
    show_assignment: bool = False
    show_phase_derived: bool = False
    effort_status: bool = False
    phase_derived_section: bool = False
    tally_type: str | None = None
    product_overview: bool = False


GOAL = Role("goal", EFFORT_TYPE, ("goal", "kind"), _all(_state("active"), _not_closed))
ACCEPTANCE = Role(
    "acceptance",
    ACCEPTANCE_TYPE,
    ("requirement", "method", "effort", "verify_command"),
    _state("active"),
)
FINDING_OPEN = Role(
    "finding",
    FINDING_TYPE,
    ("claim", "basis", "invalidated_when", "needs"),
    _state("asserted"),
)

GATE_ROLES = (
    Role(
        "blocking-question",
        QUESTION_TYPE,
        ("blocking", "scope"),
        gate="blocking-question",
    ),
    Role(
        "needs-human",
        FINDING_TYPE,
        ("claim", "needs"),
        gate="needs-human",
    ),
    Role(
        "unsigned-manual-check",
        CHECK_RUN_TYPE,
        ("criterion_id", "result", "method", "signed_by"),
        gate="unsigned-check",
    ),
)

HANDOFF = View(
    "handoff",
    "Project Handoff",
    (
        GOAL,
        Role("pending-phase-close", PHASE_TYPE, (), _state("in_progress")),
        Role(
            "latest-proof",
            PROOF_PACKET,
            ("phase", "effort", "revision", "kind"),
            _state("recorded"),
        ),
        Role(
            "in-progress",
            WORK_ITEM_TYPE,
            ("title", "phase", "kind", "effort"),
            _state("in_progress"),
        ),
        *GATE_ROLES,
        Role(
            "backlog",
            IDEA_TYPE,
            ("effort", "status"),
            _all(_state("active"), is_open_backlog_idea),
        ),
    ),
    group_by="effort",
    show_assignment=True,
    effort_status=True,
)

HOOK_ROLE_NAMES = (
    "goal",
    "pending-phase-close",
    "in-progress",
    "blocking-question",
    "needs-human",
    "unsigned-manual-check",
)
HOOK_ROLES = tuple(role for role in HANDOFF.roles if role.name in HOOK_ROLE_NAMES)
HOOK_VIEW = replace(HANDOFF, roles=HOOK_ROLES, effort_status=False)

_WORK_FIELDS = ("title", "phase", "kind", "effort")

PLAN = View(
    "plan",
    "Project Plan",
    (
        Role(
            "phase",
            PHASE_TYPE,
            ("title", "ordinal", "effort"),
            _state(*OPEN_STAGED_STATES),
        ),
        Role(
            "work",
            WORK_ITEM_TYPE,
            _WORK_FIELDS,
            _state(*OPEN_STAGED_STATES),
        ),
        ACCEPTANCE,
    ),
    group_by="phase",
    order_by="ordinal",
    show_assignment=True,
    show_phase_derived=True,
)

VERIFICATION = View(
    "verification",
    "Project Verification",
    (
        ACCEPTANCE,
        Role(
            "check",
            CHECK_RUN_TYPE,
            ("criterion_id", "revision", "result", "method", "signed_by"),
        ),
        Role(
            "observation",
            OBSERVATION_TYPE,
            ("what_was_observed", "effort"),
        ),
        FINDING_OPEN,
    ),
    group_by="subject",
    phase_derived_section=True,
)

STATUS = View(
    "status",
    "Project Status",
    (Role("work", WORK_ITEM_TYPE, _WORK_FIELDS),),
    group_by="phase",
    order_by="ordinal",
    show_lifecycle_state=True,
    show_derived=("ready", "wave"),
    show_assignment=True,
    show_phase_derived=True,
    tally_type=CHECK_RUN_TYPE,
)

ROADMAP = View(
    "roadmap",
    "Project Roadmap",
    (
        Role(
            "area",
            AREA_TYPE,
            ("title",),
            _all(_state("active"), _not_retired_area),
            own_group=True,
        ),
        Role(
            "idea",
            IDEA_TYPE,
            (
                "status",
                "state",
                "dismissed_reason",
                "replaced_by",
                "kind",
                "labels",
                "effort",
                "source",
            ),
            _all(_state("active"), is_roadmap_idea),
        ),
    ),
    group_by="area",
    group_default="untriaged",
    product_overview=True,
)

VIEWS = {v.name: v for v in (HANDOFF, PLAN, VERIFICATION, STATUS, ROADMAP)}


def derive_roadmap_ideas(
    records: list[Record], *, delivered: bool = False, dismissed: bool = False
) -> list[Record]:
    placements = current_placements(records)
    phases = current_phases(records)
    derived: list[Record] = []
    for record in records:
        if record["record_type"] != IDEA or not is_roadmap_idea(record):
            derived.append(record)
            continue
        idea = read_idea(record)
        phase = phases.get(idea.phase)
        state = idea_state(idea, phase["lifecycle_state"] if phase is not None else None)
        fields: dict[str, JsonValue] = {"area": home_area(idea, placements)}
        if (idea.status == "dismissed" and not dismissed) or (
            state == "delivered" and not delivered
        ):
            continue
        if state != idea.status:
            fields["state"] = state
        derived.append(with_fields(record, **fields))
    return derived


def filter_ideas(records: list[Record], kind: str | None, label: str | None) -> list[Record]:
    if kind is None and label is None:
        return records

    def keep(record: Record) -> bool:
        if record["record_type"] != IDEA:
            return True
        idea = read_idea(record)
        return (kind is None or idea.kind == kind) and (label is None or label in idea.labels)

    return [record for record in records if keep(record)]


def subject_related(parent: str, other: str) -> bool:
    if not parent or not other:
        return False
    if other == parent:
        return True
    if not other.startswith(parent):
        return False
    return not other[len(parent)].isalnum()


def _title(value: str) -> str:
    return " ".join(part.replace("-", " ").title() for part in value.split(":"))


def _display(value: JsonValue) -> str:
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return str(value)


def _empty(value: JsonValue) -> bool:
    return value is None or value == "" or value == []


def _derived_value(record: Record, name: str) -> JsonValue:
    if name == "corrected":
        if record["id"] in corrected_ids((record,), snapshot=False):
            return True
        return None
    derived = record.get("derived")
    if derived is None:
        return None
    values: dict[str, JsonValue] = {}
    ready = derived.get("ready")
    if ready is not None:
        values["ready"] = ready
    wave = derived.get("wave")
    if wave is not None:
        values["wave"] = wave
    referenced_by = derived.get("referenced_by")
    if referenced_by is not None:
        references: dict[str, JsonValue] = {}
        for subject, ids in referenced_by.items():
            references[subject] = list(ids)
        values["referenced_by"] = references
    return values.get(name)


def _in_effort(record: Record, effort: str | None) -> bool:
    return in_effort(record, effort)


def _group_key(record: Record, view: View, role: Role) -> str:
    group_by = view.group_by
    if role.own_group:
        return str(record.get("subject", "default"))
    if group_by == "scope":
        return str(field_value(record, "scope", "default"))
    if group_by == "subject":
        return str(record.get("subject", "default"))
    if group_by == "effort" and record["record_type"] == FINDING_TYPE and effort_of(record) is None:
        area = field_value(record, "area")
        return f"area {area}" if area else str(record.get("subject", "default"))
    if view.group_default is not None and _empty(field_value(record, group_by)):
        return view.group_default
    return str(field_value(record, group_by, record.get("subject", "default")))


def _group_ordinal(order_field: str, records: list[Record]) -> int | None:
    for candidate in sorted(records, key=lambda record: record.get("id", "")):
        value = integer_field(candidate, order_field)
        if value is not None:
            return value
    return None


def _group_sort_key(
    order_field: str | None, records: list[Record]
) -> Callable[[str], tuple[int, tuple[int, str] | tuple[str]]]:
    by_subject: dict[str, list[Record]] = {}
    if order_field:
        for record in records:
            by_subject.setdefault(record["subject"], []).append(record)

    def key(name: str) -> tuple[int, tuple[int, str] | tuple[str]]:
        if order_field:
            ordinal = _group_ordinal(order_field, by_subject.get(name, []))
            if ordinal is not None:
                return (0, (ordinal, name))
        return (1, (name,))

    return key


def _executor_bits(
    record: Record,
    records: list[Record],
    settings: ExecutorSettings,
) -> list[str]:
    phase = record_scope(record).phase
    wave = _derived_value(record, "wave")
    members = [
        candidate
        for candidate in live_work_items(phase, records)
        if candidate.get("lifecycle_state") == "planned"
        and effort_of(candidate) == effort_of(record)
        and _derived_value(candidate, "wave") == wave
        and (wave is not None or candidate["id"] == record["id"])
    ]
    task = executor_task(record)
    assignment = task_assignment(record, records)
    if (
        record.get("lifecycle_state") in ("in_progress", "done")
        and assignment is not None
        and assignment.assignee in ("inline", "subagent")
    ):
        task = replace(task, assignee=assignment.assignee)
    mode = task_executor(
        task,
        [executor_task(candidate) for candidate in members] or [task],
        small_wave_budget_minutes=settings.small_wave_budget_minutes,
        lone_task_inline_minutes=settings.lone_task_inline_minutes,
    )
    planned = (
        record.get("lifecycle_state") == "planned"
        and task.assignee not in ("inline", "subagent")
        and not task.executor
    )
    prefix = "executor: predicted " if planned else "executor: "
    return [f"{prefix}{mode}"]


def _assignment_bits(
    record: Record,
    records: list[Record],
    settings: ExecutorSettings,
    show_executor: bool,
) -> list[str]:
    if record["record_type"] != WORK_ITEM_TYPE:
        return []
    assignment = task_assignment(record, records)
    bits: list[str] = []
    if assignment is not None and assignment.assignee:
        bits.append(f"assignee: {assignment.assignee}")
    if assignment is not None and assignment.write_root:
        bits.append(f"write root: {assignment.write_root}")
    if show_executor:
        bits.extend(_executor_bits(record, records, settings))
    return bits


@dataclass(frozen=True)
class AbsentRepository:
    path: Path


HeadOf = Callable[[str], str | AbsentRepository | None]


def phase_head_of(records: list[Record], root: Path) -> HeadOf:
    def head_of(phase: str) -> str | AbsentRepository | None:
        model = current_phase_model(phase, records)
        if model is None:
            return None
        try:
            place = phase_place(model, root)
        except LandingPlaceError:
            return None
        if not place.repo.is_dir():
            return AbsentRepository(place.repo)
        return Git(place.repo).resolve(place.branch)

    return head_of


def _effort_pool(records: list[Record], effort: str | None) -> list[Record]:
    if effort is None:
        return records
    return [r for r in records if effort_of(r) in (None, effort)]


def _phase_derived_lines(
    records: list[Record],
    phase: str,
    effort: str | None = None,
    requirement_index: RequirementIndex | None = None,
    stage: PhaseProgress | None = None,
    head_of: HeadOf | None = None,
) -> list[str]:
    members = [
        item
        for item in live_work_items(phase, records)
        if effort is None or effort_of(item) in (None, effort)
    ]
    progress = count_phase_items(members)
    stage_text = _stage_text(stage)
    found = head_of(phase) if head_of is not None else None
    head = None if isinstance(found, AbsentRepository) else found
    statuses = requirement_status(
        _effort_pool(records, effort) if requirement_index is None else records,
        phase,
        head,
        index=requirement_index,
    )
    constraints = standing_constraint_status(records, phase, head)
    if progress.total == 0 and not statuses and not constraints and not stage_text:
        return []
    lines: list[str] = []
    if progress.total:
        counts = ", ".join(f"{state}: {count}" for state, count in progress.counts.items())
        lines += ["### Progress", f"- {progress.done}/{progress.total} done ({counts})"]
        if progress.in_progress:
            lines.append(f"- in progress: {', '.join(progress.in_progress)}")
        lines.append("")
    if isinstance(found, AbsentRepository) and (statuses or constraints):
        lines += [
            "_Results are not compared with the phase branch: "
            f"repository `{found.path}` is not on this computer._",
            "",
        ]
    if statuses:
        lines.append("### Requirements")
        for requirement, status in statuses.items():
            suffix = f" _(assessment: {status.assessment_id})_" if status.assessment_id else ""
            lines.append(f"- **{requirement}**: {status.assessed or status.status}{suffix}")
        lines.append("")
    if constraints:
        lines.append("### Standing constraints")
        for constraint in constraints:
            row = f"- **{constraint.name}** ({constraint.area}): {constraint.outcome}"
            row += f" _(pinned: {constraint.pinned_id})_"
            if head:
                row += f" _(at {head[:7]})_"
            if constraint.check_run_id:
                row += f" _(check-run: {constraint.check_run_id})_"
            if constraint.newer_id:
                row += f" _(newer version: {constraint.newer_id})_"
            if constraint.outcome == "violated":
                first = constraint.evidence.strip().splitlines()
                if first:
                    row += f": {first[0]}"
            lines.append(row)
        lines.append("")
    if stage_text:
        lines += ["### Stage", f"- {stage_text}", ""]
    return lines


def _stage_text(progress: PhaseProgress | None) -> str:
    if progress is None:
        return ""
    if progress.current is None:
        return progress.reason
    return f"{progress.current} ({progress.reason})" if progress.reason else progress.current


def _status_bits(
    record: Record,
    view: View,
    tally: Mapping[str, list[Record]],
    records: list[Record],
    settings: ExecutorSettings = DEFAULT_EXECUTOR_SETTINGS,
) -> list[str]:
    bits: list[str] = []
    if view.show_lifecycle_state:
        bits.append(f"state: {record.get('lifecycle_state')}")
    for name in view.show_derived:
        value = _derived_value(record, name)
        if value is not None:
            bits.append(f"{name}: {value}")
    if view.show_assignment:
        bits.extend(
            _assignment_bits(
                record,
                records,
                settings,
                show_executor=view.name == "plan",
            )
        )
    if view.tally_type:
        subject = record.get("subject", "")
        passed = failed = 0
        for candidate in tally.get(subject, ()):
            if read_check_run(candidate).result in FAILING_RESULT_VALUES:
                failed += 1
            else:
                passed += 1
        bits.append(f"criteria: {passed} pass / {failed} fail")
    return bits


def _record_line(record: Record, role: Role, extra_bits: list[str], link: bool = True) -> str:
    bits: list[str] = []
    for name, value in named_fields(record, role.fields):
        if name in SUPPRESSED_FIELDS or _empty(value):
            continue
        bits.append(_display(value))
    bits.extend(extra_bits)
    summary = "; ".join(bits)
    owner = field_value(record, "owner") if "owner" in role.fields else None
    if not link:
        note = f" _(owner: {owner})_" if owner else ""
        if summary:
            return f"- **{record['subject']}**: {summary}{note}"
        return f"- {record['subject']}{note}"
    extra = f"owner: {owner}, " if owner else ""
    ref = record["id"]
    if summary:
        return f"- **{record['subject']}**: {summary} _({extra}id: {ref})_"
    if owner:
        return f"- {record['subject']} _(owner: {owner}, id: {ref})_"
    return f"- {record['subject']} _(id: {ref})_"


def group_records(
    view: View, records: list[Record], effort: str | None
) -> dict[str, dict[str, list[Record]]]:
    scoped = records if effort is None else [r for r in records if _in_effort(r, effort)]
    groups: dict[str, dict[str, list[Record]]] = {}
    gates: dict[str, list[Record]] | None = None
    for role in view.roles:
        if role.gate is None:
            picked = [r for r in scoped if r["record_type"] == role.record_type and role.select(r)]
        else:
            if gates is None:
                gates = {}
                with prepare_records(scoped):
                    for human_gate in human_gates(scoped):
                        gates.setdefault(human_gate.kind, []).append(human_gate.record)
            picked = [r for r in gates.get(role.gate, []) if r["record_type"] == role.record_type]
        for record in picked:
            if role.name == "pending-phase-close":
                record_effort = effort_of(record)
                members = [
                    item
                    for item in live_work_items(record["subject"], records)
                    if _in_effort(item, effort)
                    and (record_effort is None or effort_of(item) in (None, record_effort))
                ]
                progress = count_phase_items(members)
                if not progress.total or progress.done != progress.total:
                    continue
            key = _group_key(record, view, role)
            groups.setdefault(key, {r.name: [] for r in view.roles})
            groups[key][role.name].append(record)
    return groups


def group_lines(
    view: View,
    name: str,
    group: dict[str, list[Record]],
    tally: Mapping[str, list[Record]],
    records: list[Record],
    *,
    link: bool = True,
    effort: str | None = None,
    settings: ExecutorSettings = DEFAULT_EXECUTOR_SETTINGS,
    requirement_index: RequirementIndex | None = None,
    progress: Mapping[str, PhaseProgress] | None = None,
    status: str | None = None,
    head_of: HeadOf | None = None,
    after_goal: Sequence[str] = (),
) -> list[str]:
    progress = progress or {}
    lines = [f"## {name}" if status is None else f"## {name} ({status})", ""]
    for role in view.roles:
        if status is not None and role.gate is not None:
            continue
        items = sorted(
            group.get(role.name) or [],
            key=lambda r: (r.get("subject", ""), r.get("id", "")),
        )
        if items:
            lines.append(f"### {_title(role.name)}")
            for record in items:
                bits = _status_bits(record, view, tally, records, settings)
                if role.name == "pending-phase-close":
                    stage_text = _stage_text(progress.get(record["subject"]))
                    if stage_text:
                        bits.append(f"stage: {stage_text}")
                lines.append(_record_line(record, role, bits, link))
            lines.append("")
        if role.name == GOAL.name:
            lines += after_goal
    if view.show_phase_derived:
        lines += _phase_derived_lines(
            records, name, effort, requirement_index, progress.get(name), head_of
        )
    return lines


def clock() -> datetime:
    override = os.environ.get("ORCHESTRA_NOW")
    if override:
        moment = datetime.fromisoformat(override.replace("Z", "+00:00"))
        return moment if moment.tzinfo else moment.replace(tzinfo=UTC)
    return datetime.now(UTC)


def effort_statuses(records: list[Record], now: datetime | None = None) -> dict[str, EffortStatus]:
    return _effort_statuses(records, now or clock())


_GATE_HEADINGS: tuple[tuple[HumanGateKind, str], ...] = (
    ("blocking-question", "Blocking Question"),
    ("needs-human", "Needs Human"),
    ("unsigned-check", "Unsigned Manual Check"),
    ("open-question", "Open Question"),
)


def _gate_section_lines(records: list[Record], effort: str, gates: list[HumanGate]) -> list[str]:
    rows = gate_rows(records, effort, gates=gates)
    lines: list[str] = []
    for kind, heading in _GATE_HEADINGS:
        found = [
            f"- **{row.subject}**{f': {row.text}' if row.text else ''} _(id: {row.record_id})_"
            for row in rows
            if row.kind == kind
        ]
        if found:
            lines += [f"### {heading}", *found, ""]
    return lines


def _needs_lines(items: list[NeedsYouItem]) -> list[str]:
    if not items:
        return []
    lines = ["### Needs You"]
    for item in items:
        lines += [f"- **{item.title}**: {item.text}", f"  - {item.prompt}"]
    return [*lines, ""]


def milestone_lines(records: list[Record], effort: str, *, link: bool = True) -> list[str]:
    found = open_milestones(records, effort)
    if not found:
        return []
    lines = ["### Milestones"]
    for item in found:
        ref = f" _(id: {item.facts.id})_" if link else ""
        lines.append(
            f"- **{item.facts.subject}**: {item.facts.title}; "
            f"{item.done}/{item.total} phases done{ref}"
        )
    return [*lines, ""]


def _deviation_summary(records: list[Record], effort: str) -> str:
    outcomes = latest_outcomes(records, effort, len(records))
    if not outcomes:
        return ""
    planned = tagged = excluded = 0
    for item in outcomes:
        deviations, problems = parse_deviations(item.outcome.deviations)
        planned += sum(deviation.cause == "plan" for deviation in deviations)
        tagged += len(deviations)
        excluded += len(problems)
    summary = (
        f"{planned}/{tagged} [plan] ({planned / tagged:.1%})"
        if tagged
        else "no deviation is tagged"
    )
    return f"Deviation causes: {summary}, {excluded} without a valid tag excluded."


def _outcome_lines(records: list[Record], effort: str) -> list[str]:
    found = latest_outcomes(records, effort, RECENT_OUTCOMES)
    if not found:
        return []
    lines = ["### Recent Outcomes", ""]
    for item in found:
        lines += [f"#### {item.phase}: {item.title} _(id: {item.id})_", ""]
        for heading, text in (
            ("Landed", item.outcome.landed),
            ("Deferred", item.outcome.deferred),
        ):
            if text:
                lines += [f"**{heading}**", "", text, ""]
    return lines


def _item_lines(heading: str, empty: str, items: list[ProductItem]) -> list[str]:
    lines = [f"## {heading}", ""]
    if not items:
        return [*lines, empty, ""]
    lines += [f"- **{i.title}** ({i.status}): {i.description}" for i in items]
    return [*lines, ""]


def _product_lines(records: list[Record]) -> list[str]:
    lines = ["## Product", ""]
    product = current_product(records)
    if product is None:
        lines += ["_No product statement._", ""]
    else:
        lines += [product.purpose, "", f"Audience: {product.audience}", ""]
    items = current_product_items(records)
    lines += _item_lines(
        "Capabilities", "_No capabilities._", [i for i in items if i.status == "current"]
    )
    lines += _item_lines("Goals", "_No goals._", [i for i in items if i.status == "planned"])
    return lines


def render_view(
    view: View,
    records: list[Record],
    *,
    effort: str | None = None,
    statuses: Mapping[str, EffortStatus] | None = None,
    progress: Mapping[str, PhaseProgress] | None = None,
    root: Path | None = None,
    head_of: HeadOf | None = None,
    delivered: bool = False,
    dismissed: bool = False,
) -> str:
    settings = DEFAULT_EXECUTOR_SETTINGS
    if view.name == "roadmap":
        records = derive_roadmap_ideas(records, delivered=delivered, dismissed=dismissed)
    if view.name == "plan":
        if root is None:
            raise ValueError("plan view requires a root")
        settings = executor_settings_at(root)
    with prepare_records(records):
        requirement_index = None
        if view.show_phase_derived or view.phase_derived_section:
            scoped = _effort_pool(records, effort)
            with prepare_records(scoped):
                requirement_index = RequirementIndex(scoped)
        tally: dict[str, list[Record]] = {}
        if view.tally_type:
            for candidate in records_of_type(records, view.tally_type):
                subject = candidate["subject"]
                if not subject:
                    continue
                tally.setdefault(subject, []).append(candidate)
                for index, character in enumerate(subject):
                    if index and not character.isalnum():
                        tally.setdefault(subject[:index], []).append(candidate)
        groups = group_records(view, records, effort)
        labels: Mapping[str, EffortStatus] = {}
        if view.effort_status:
            labels = statuses if statuses is not None else effort_statuses(records)
        for name in labels:
            if effort in (None, name):
                groups.setdefault(name, {})

        missing = {
            phase: found.gate_missing
            for phase, found in (progress or {}).items()
            if found.gate_missing is not None
        }
        merged = {phase for phase, found in (progress or {}).items() if found.current == "close"}
        gates = human_gates(records) if labels else []
        attention = {
            name: [
                *_gate_section_lines(records, name, gates),
                *_needs_lines(
                    []
                    if status == "closed"
                    else needs_you_items(
                        records,
                        name,
                        pull_requests={},
                        gate_missing=missing,
                        branch_merged=merged,
                        stopped_runs={},
                    )
                ),
            ]
            for name, status in labels.items()
        }
        overview = {
            name: [*milestone_lines(records, name), *_outcome_lines(records, name)]
            for name, status in labels.items()
            if status != "closed"
        }

        lines = [
            f"# {view.title}",
            "",
            "> Derived view — not authoritative. Edit underlying records, not this file.",
            "",
        ]
        if view.product_overview:
            lines += _product_lines(records)
        if view.name == "plan":
            for name, model in current_efforts(records).items():
                if (
                    model.status != "closed"
                    and effort in (None, name)
                    and (summary := _deviation_summary(records, name))
                ):
                    lines += [f"## {name}", "", "### Goal", model.goal, "", summary, ""]
        if not groups:
            lines += ["_No matching records._", ""]
        for name in sorted(groups, key=_group_sort_key(view.order_by, records)):
            lines += group_lines(
                view,
                name,
                groups[name],
                tally,
                records,
                effort=effort,
                settings=settings,
                requirement_index=requirement_index,
                progress=progress,
                status=labels.get(name),
                head_of=head_of,
                after_goal=overview.get(name, ()),
            )
            lines += attention.get(name, [])
        if groups and view.phase_derived_section:
            lines += _phase_section_lines(
                groups, records, effort, requirement_index, progress or {}, head_of
            )
        return "\n".join(lines)


def _phase_section_lines(
    groups: dict[str, dict[str, list[Record]]],
    records: list[Record],
    effort: str | None,
    requirement_index: RequirementIndex | None,
    progress: Mapping[str, PhaseProgress],
    head_of: HeadOf | None = None,
) -> list[str]:
    phases = sorted(
        {
            phase
            for group in groups.values()
            for items in group.values()
            for record in items
            if (phase := record_scope(record).phase)
        }
    )
    lines: list[str] = []
    for phase in phases:
        derived = _phase_derived_lines(
            records, phase, effort, requirement_index, progress.get(phase), head_of
        )
        if derived:
            lines += [f"## Phase {phase}", "", *derived]
    return lines


BRIEF_ROLES = (
    Role("work", WORK_ITEM_TYPE, _WORK_FIELDS, _state(*OPEN_STAGED_STATES)),
    ACCEPTANCE,
    FINDING_OPEN,
    Role(
        "constraint",
        CONSTRAINT_TYPE,
        ("statement", "applies_to", "effort"),
        _state("active"),
    ),
    Role("amendment", ASSIGNMENT_AMENDMENT_TYPE, ("assignment", "effort")),
)
_BRIEF_TITLES = {
    "work": "Work Item",
    "acceptance": "Acceptance Criteria",
    "finding": "Findings",
    "constraint": "Constraints",
    "amendment": "Unapplied Amendments",
}


def _brief_in_scope(role: Role, subject: str, effort: str | None, record: Record) -> bool:
    if role.name == "work":
        return record.get("subject") == subject
    if role.name == "constraint":
        return record_scope(record).effort == effort
    return subject_related(subject, record.get("subject") or "")


def _brief_block(record: Record, role: Role) -> str:
    bits = [
        f"**{name}**: {_display(value)}"
        for name, value in named_fields(record, role.fields)
        if not _empty(value)
    ]
    if record.get("lifecycle_state"):
        bits.append(f"state: {record['lifecycle_state']}")
    lines = [f"### {record.get('subject')}"]
    if bits:
        lines.append("; ".join(bits))
    body = (record.get("body") or "").strip()
    if body:
        lines += ["", body]
    lines.append("")
    return "\n".join(lines)


def _phase_record(records: list[Record], record_type: str, phase: str | None) -> Record | None:
    return next(
        (
            r
            for r in records
            if r["record_type"] == record_type
            and r.get("lifecycle_state") == "active"
            and record_scope(r).phase == phase
        ),
        None,
    )


def _brief_acceptance_in_scope(work_item: Record, record: Record) -> bool:
    return record_scope(record) == record_scope(work_item)


def _orientation(work_item: Record, records: list[Record]) -> str:
    facts = work_item_facts(work_item)
    sections = body_sections(work_item.get("body") or "")
    lines = ["## Orientation", ""]
    for name, value in (("assignee", facts.assignee), ("write_root", facts.write_root)):
        if value is not None:
            lines.append(f"**{name}**: {_display(value)}")
    if len(lines) > 2:
        lines.append("")
    for name in ("Description", "Approach"):
        if sections.get(name):
            lines += [f"### Work item {name}", "", sections[name], ""]
    phase = facts.scope.phase
    spec_lines = (
        {rid: f"{rid}: {text}" for rid, text in phase_requirements(records, phase)}
        if phase is not None
        else {}
    )
    description_lines = requirement_lines(sections.get("Description", ""))
    requirements = [
        spec_lines.get(rid) or description_lines.get(rid) or rid for rid in facts.requirements
    ]
    if requirements:
        lines += ["### Requirements", "", *(f"- {text}" for text in requirements), ""]
    design = _phase_record(records, DESIGN_TYPE, phase)
    if design:
        design_sections = body_sections(design.get("body") or "")
        for name in ("Invariants", "Assumptions"):
            if design_sections.get(name):
                lines += [f"### Design {name}", "", design_sections[name], ""]
    decisions: list[str] = []
    for name in facts.decisions:
        decision = next(
            (r for r in records if r["record_type"] == DECISION_TYPE and r["subject"] == name),
            None,
        )
        choice = decision_choice(decision) if decision else None
        decisions.append(f"- {name}: {_display(choice)}" if not _empty(choice) else f"- {name}")
    if decisions:
        lines += ["### Decisions", "", *decisions, ""]
    if len(lines) == 2:
        lines += ["_None._", ""]
    return "\n".join(lines)


def _brief_work_item(subject: str, records: list[Record]) -> Record:
    work_role = BRIEF_ROLES[0]
    work_item = next(
        (
            r
            for r in records
            if r["record_type"] == work_role.record_type
            and r.get("subject") == subject
            and work_role.select(r)
        ),
        None,
    )
    if work_item is None:
        raise ViewError(f"no work item found for subject {subject!r}")
    return work_item


def _brief_document(subject: str, sections: list[str]) -> str:
    return "\n".join(
        [
            f"# Brief: {subject}",
            "",
            "> Derived brief — not authoritative. Composed on demand by "
            "`orchestra brief`; edit records, not this output.",
            "",
            *sections,
        ]
    )


def _render_legacy_brief(subject: str, work_item: Record, records: list[Record]) -> str:
    effort = record_scope(work_item).effort
    sections: list[str] = [_orientation(work_item, records)]
    for role in BRIEF_ROLES:
        selected = sorted(
            (
                r
                for r in records
                if r["record_type"] == role.record_type
                and role.select(r)
                and _brief_in_scope(role, subject, effort, r)
                and (role.name != "acceptance" or _brief_acceptance_in_scope(work_item, r))
            ),
            key=lambda r: (r.get("subject") or "", r.get("id") or ""),
        )
        lines = [f"## {_BRIEF_TITLES.get(role.name, _title(role.name))}", ""]
        if selected:
            lines += [_brief_block(r, role) for r in selected]
        else:
            lines += ["_None._", ""]
        sections.append("\n".join(lines))
    return _brief_document(subject, sections)


def _meta_lines(pairs: list[tuple[str, str]]) -> list[str]:
    return [f"**{name}**: {value}" for name, value in pairs]


def _task_scope(work_item: Record) -> str:
    facts = work_item_facts(work_item)
    item = read_work_item(work_item)
    pairs: list[tuple[str, str]] = []
    if item.title:
        pairs.append(("title", item.title))
    if facts.scope.phase:
        pairs.append(("phase", facts.scope.phase))
    if facts.scope.effort:
        pairs.append(("effort", facts.scope.effort))
    state = work_item.get("lifecycle_state")
    if state:
        pairs.append(("state", state))
    if facts.assignee is not None:
        pairs.append(("assignee", facts.assignee))
    if facts.write_root is not None:
        pairs.append(("write_root", facts.write_root))
    if facts.requirements:
        pairs.append(("requirements", ", ".join(facts.requirements)))
    if item.touches:
        pairs.append(("touches", ", ".join(item.touches)))
    if item.depends_on:
        pairs.append(("depends_on", ", ".join(item.depends_on)))
    lines = ["## Task Scope", ""]
    if pairs:
        lines += [*_meta_lines(pairs), ""]
    sections = body_sections(work_item.get("body") or "")
    for name in ("Description", "Approach"):
        text = sections.get(name)
        if text:
            lines += [f"### {name}", "", text, ""]
    if len(lines) == 2:
        lines += ["_None._", ""]
    return "\n".join(lines)


def _locked_contract(work_item: Record, blueprint: Blueprint) -> str:
    filtered = filter_contract_for_requirements(
        blueprint.contract, work_item_facts(work_item).requirements
    )
    lines = [
        "## Locked Contract",
        "",
        (f"**domain**: {blueprint.domain}; **contract_sha256**: `{blueprint.contract_sha256}`"),
        "",
    ]
    if filtered:
        lines += [filtered, ""]
    return "\n".join(lines)


def _pinned_artifact_section(artifacts: tuple[PinnedArtifact, ...]) -> str | None:
    if not artifacts:
        return None
    lines = ["## Pinned Artifacts", ""]
    rendered = render_pinned_artifacts(artifacts)
    if rendered:
        lines.append(rendered)
    lines.append("")
    return "\n".join(lines)


def _implementation_plan(blueprint: Blueprint) -> str:
    return "\n".join(["## Implementation Plan", "", blueprint.implementation_plan, ""])


def _record_by_id(records: list[Record], record_id: str) -> Record | None:
    return next((record for record in records if record["id"] == record_id), None)


def _unrendered_constraints(
    records: list[Record], blueprint: Blueprint, rendered_ids: frozenset[str]
) -> list[Record]:
    extras: list[Record] = []
    seen: set[str] = set()
    for constraint_id in blueprint.standing_constraints:
        if constraint_id in rendered_ids or constraint_id in seen:
            continue
        seen.add(constraint_id)
        record = _record_by_id(records, constraint_id)
        if record is None:
            raise ViewError(f"pinned standing constraint {constraint_id!r} was not found")
        extras.append(record)
    return extras


def _architecture_section(
    records: list[Record], work_item: Record, blueprint: Blueprint
) -> str | None:
    touches = read_work_item(work_item).touches
    matched, rendered_ids = render_architecture_context_with_constraints(records, touches)
    extras = _unrendered_constraints(records, blueprint, rendered_ids)
    if not matched and not extras:
        return None
    lines = ["## Architecture Context", ""]
    if matched:
        lines += [matched, ""]
    if extras:
        heading = "### Pinned Standing Constraints" if matched else "### Standing Constraints"
        lines += [
            heading,
            "",
            "\n\n".join(
                render_standing_constraint(read_standing_constraint(record)) for record in extras
            ),
            "",
        ]
    return "\n".join(lines)


def _done_checklist() -> str:
    return "\n".join(
        [
            "## Done Checklist",
            "",
            "- Write or update tests matching the Locked Contract's proof intent.",
            "- Run scoped verification checks (tests, typecheck, lint/format) before committing.",
            "- Commit changes inside the assigned worktree and report exact commands and results.",
            "",
        ]
    )


def _render_blueprint_brief(
    subject: str,
    work_item: Record,
    records: list[Record],
    blueprint: Blueprint,
    root: Path | None,
    project: Project | None,
) -> str:
    verified_artifacts = load_verified_blueprint_artifacts(root, blueprint, project=project)
    sections = [_task_scope(work_item), _locked_contract(work_item, blueprint)]
    pinned = _pinned_artifact_section(verified_artifacts)
    if pinned is not None:
        sections.append(pinned)
    sections.append(_implementation_plan(blueprint))
    architecture = _architecture_section(records, work_item, blueprint)
    if architecture is not None:
        sections.append(architecture)
    sections.append(_done_checklist())
    return _brief_document(subject, sections)


def render_brief(
    subject: str,
    records: list[Record],
    *,
    root: Path | None = None,
    project: Project | None = None,
) -> str:
    work_item = _brief_work_item(subject, records)
    phase = record_scope(work_item).phase
    blueprint = current_blueprint(records, phase) if phase else None
    phase_record = current_phase(phase, records) if phase else None
    slugs = (
        optional_text_list(phase_record, record_payload(phase_record), "repairs")
        if phase_record
        else ()
    )
    repairs = repair_section(linked_repairs(slugs, records), records)
    brief = (
        _render_legacy_brief(subject, work_item, records)
        if blueprint is None
        else _render_blueprint_brief(subject, work_item, records, blueprint, root, project)
    )
    return f"{brief.rstrip()}\n\n{repairs}\n" if repairs else brief


def load_records(project: Project) -> list[Record]:
    from orchestra.canon.derive import attach_derived_all

    return readable_acceptances(
        readable_work_items(
            readable_records(attach_derived_all(project.records(), project.derived()))
        )
    )


def open_efforts(records: list[Record]) -> set[str]:
    return {name for name, status in effort_statuses(records).items() if status != "closed"}


def group_subjects(group: dict[str, list[Record]]) -> list[str]:
    return sorted({str(r.get("subject", "")) for items in group.values() for r in items})
