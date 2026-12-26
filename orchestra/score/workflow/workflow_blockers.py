from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from orchestra.canon.check_run import CheckRun, read_check_run, read_check_runs
from orchestra.canon.lifecycle import SETTLED_STAGED_STATES
from orchestra.canon.types import Record
from orchestra.score.lookups import (
    cached_records,
    check_run_criteria,
    corrected_ids,
    current_phases,
    dependencies,
    latest_record,
    live_work_items,
    records_of_type,
)
from orchestra.tools.errors import OrchestraError


class WorkflowBlockerError(OrchestraError, ValueError):
    pass


class PhaseDependencyError(WorkflowBlockerError):
    pass


@dataclass(frozen=True)
class WorkflowBlocker:
    record: Record
    scope: Literal["task", "phase", "effort"]
    phase: str | None
    task: str | None = None


HumanGateKind = Literal["blocking-question", "open-question", "needs-human", "unsigned-check"]


@dataclass(frozen=True)
class HumanGate:
    kind: HumanGateKind
    record: Record
    clears: str


OPEN_FINDING_STATES = ("asserted", "supported", "disputed")
CHECK_RUN_TYPE = "tuner:check-run"
QUESTION_TYPE = "score:continuity-question"
FINDING_TYPE = "tuner:finding"
CLEARS: dict[str, str] = {
    "blocking-question": QUESTION_TYPE,
    "open-question": QUESTION_TYPE,
    "needs-human": FINDING_TYPE,
    "unsigned-check": CHECK_RUN_TYPE,
}


def is_open_finding(record: Record) -> bool:
    return (
        record["record_type"] == FINDING_TYPE
        and _payload_text(record, "needs") == "human"
        and record["lifecycle_state"] in OPEN_FINDING_STATES
    )


def _is_open_question(record: Record) -> bool:
    return record["record_type"] == QUESTION_TYPE and record["lifecycle_state"] == "open"


def _is_blocking_question(record: Record) -> bool:
    return _is_open_question(record) and record["payload"].get("blocking") is True


def _plan_review_phase(record: Record, phases: Mapping[str, Record]) -> str | None:
    scope = _payload_text(record, "scope")
    if not scope.startswith("plan-review:"):
        return None
    subject = scope.removeprefix("plan-review:")
    phase = phases.get(subject)
    if phase is None or _payload_text(phase, "effort") != record["subject"]:
        return None
    declared = _payload_text(record, "phase")
    return subject if not declared or declared == subject else None


def _declared_phase(record: Record) -> object:
    return record["payload"].get("phase")


def _question_phase(record: Record, phases: Mapping[str, Record]) -> object:
    return _plan_review_phase(record, phases) or _declared_phase(record)


def is_settled_question(record: Record, phases: Mapping[str, Record]) -> bool:
    if not _is_open_question(record):
        return False
    subject = _question_phase(record, phases)
    phase = phases.get(subject) if isinstance(subject, str) else None
    return (
        phase is not None
        and _payload_text(phase, "effort") == record["subject"]
        and phase["lifecycle_state"] in SETTLED_STAGED_STATES
    )


def open_blocking_questions(records: Sequence[Record]) -> list[Record]:
    phases = current_phases(records)
    return [
        record
        for record in records_of_type(records, QUESTION_TYPE)
        if _is_blocking_question(record) and not is_settled_question(record, phases)
    ]


def open_plan_reviews(records: Sequence[Record], phases: tuple[str, ...]) -> list[Record]:
    current = current_phases(records)
    return [
        record
        for record in open_blocking_questions(records)
        if _plan_review_phase(record, current) in phases
    ]


def _uncorrected_manual_checks(records: Sequence[Record]) -> list[Record]:
    def build() -> list[Record]:
        corrected = corrected_ids(records)
        return [
            run.record
            for run in read_check_runs(records_of_type(records, CHECK_RUN_TYPE))
            if run.method == "manual" and run.id not in corrected
        ]

    return cached_records(records, "manual-checks", build)


def is_signed(run: Record | CheckRun) -> bool:
    typed = run if isinstance(run, CheckRun) else read_check_run(run)
    return bool(typed.signed_by.strip())


def _latest_among(acceptance: Record, runs: list[Record]) -> Record | None:
    names = check_run_criteria(acceptance)
    return latest_record(run for run in runs if read_check_run(run).criterion_id in names)


def latest_manual_check(acceptance: Record, records: Sequence[Record]) -> Record | None:
    return _latest_among(acceptance, _uncorrected_manual_checks(records))


def unsigned_manual_checks(records: Sequence[Record]) -> list[Record]:
    runs = _uncorrected_manual_checks(records)
    criteria = {run["id"]: read_check_run(run).criterion_id for run in runs}
    by_criterion: dict[str, list[Record]] = {}
    for run in runs:
        by_criterion.setdefault(criteria[run["id"]], []).append(run)
    claimed: set[str] = set()
    latest_runs: list[Record] = []
    for acceptance in records_of_type(records, "score:acceptance"):
        owned = [
            run for name in check_run_criteria(acceptance) for run in by_criterion.get(name, ())
        ]
        claimed.update(run["id"] for run in owned)
        deciding = latest_record(owned)
        if deciding is not None:
            latest_runs.append(deciding)
    unowned: dict[str, list[Record]] = {}
    for run in runs:
        if run["id"] not in claimed:
            unowned.setdefault(criteria[run["id"]] or run["id"], []).append(run)
    latest_runs.extend(
        run for group in unowned.values() if (run := latest_record(group)) is not None
    )
    unsigned: list[Record] = []
    for run in latest_runs:
        if not is_signed(run) and run not in unsigned:
            unsigned.append(run)
    return unsigned


def human_gates(records: Sequence[Record]) -> list[HumanGate]:
    gates: list[HumanGate] = []
    phases = current_phases(records)
    for record in records:
        if is_settled_question(record, phases):
            continue
        if _is_blocking_question(record):
            gates.append(HumanGate("blocking-question", record, CLEARS["blocking-question"]))
        elif _is_open_question(record):
            gates.append(HumanGate("open-question", record, CLEARS["open-question"]))
        elif is_open_finding(record):
            gates.append(HumanGate("needs-human", record, CLEARS["needs-human"]))
    gates.extend(
        HumanGate("unsigned-check", run, CLEARS["unsigned-check"])
        for run in unsigned_manual_checks(records)
    )
    return gates


def _payload_text(record: Record, key: str) -> str:
    value = record["payload"].get(key)
    return value if isinstance(value, str) else ""


def _dependencies(record: Record) -> set[str]:
    value = record["payload"].get("depends_on", [])
    if not isinstance(value, list):
        raise PhaseDependencyError(f"phase {record['subject']!r} has invalid dependencies")
    dependencies: set[str] = set()
    for item in value:
        if not isinstance(item, str):
            raise PhaseDependencyError(f"phase {record['subject']!r} has invalid dependencies")
        dependencies.add(item)
    return dependencies


def _phase_chain(phase: Record, phases: dict[str, Record]) -> set[str]:
    effort = _payload_text(phase, "effort")
    same_effort = {
        subject: record
        for subject, record in phases.items()
        if _payload_text(record, "effort") == effort
    }
    pending = [phase["subject"]]
    found: set[str] = set()
    while pending:
        subject = pending.pop()
        if subject in found:
            continue
        found.add(subject)
        current = same_effort.get(subject)
        if current is None:
            raise PhaseDependencyError(f"unknown phase dependency {subject!r}")
        for dependency in _dependencies(current):
            target = phases.get(dependency)
            if target is None:
                raise PhaseDependencyError(
                    f"phase {subject!r} depends on unknown phase {dependency!r}"
                )
            if _payload_text(target, "effort") != effort:
                raise PhaseDependencyError(
                    f"phase {subject!r} depends on phase {dependency!r} from another effort"
                )
            pending.append(dependency)
    return found


def _blocker_candidates(records: Sequence[Record]) -> list[Record]:
    def build() -> list[Record]:
        kinds = {"tuner:finding", QUESTION_TYPE}
        return [record for record in records if record["record_type"] in kinds]

    return cached_records(records, "workflow-blockers", build)


def phase_blockers(records: Sequence[Record], phase_slug: str) -> list[WorkflowBlocker]:
    phases = current_phases(records)
    phase = phases.get(phase_slug)
    if phase is None:
        raise WorkflowBlockerError(f"phase {phase_slug!r} not found")
    effort = _payload_text(phase, "effort")
    chain = _phase_chain(phase, phases)
    blockers: list[WorkflowBlocker] = []
    for record in _blocker_candidates(records):
        if is_open_finding(record):
            record_effort = _payload_text(record, "effort")
            owned_phase = _declared_phase(record)
        elif _is_blocking_question(record):
            record_effort = record["subject"]
            if is_settled_question(record, phases):
                continue
            owned_phase = _question_phase(record, phases)
        else:
            continue
        scope = _payload_text(record, "scope") if record["record_type"] == QUESTION_TYPE else ""
        is_task_question = scope.startswith("task:")
        task = scope.removeprefix("task:")
        if owned_phase is None:
            if record_effort == effort:
                if is_task_question:
                    raise WorkflowBlockerError(
                        f"question {record['id']!r} needs a phase for task {task!r}"
                    )
                blockers.append(WorkflowBlocker(record, "effort", None))
            continue
        if not isinstance(owned_phase, str):
            raise WorkflowBlockerError(f"blocker {record['subject']!r} has invalid phase")
        owner = phases.get(owned_phase)
        if owner is None or _payload_text(owner, "effort") != record_effort:
            raise WorkflowBlockerError(
                f"blocker {record['subject']!r} has a phase from another effort or no phase"
            )
        if record_effort == effort and owned_phase in chain:
            if is_task_question and not any(
                item["subject"] == task for item in live_work_items(owned_phase, records)
            ):
                raise WorkflowBlockerError(
                    f"question {record['id']!r} holds unknown task {task!r} in phase {owned_phase!r}"
                )
            if is_task_question and owned_phase == phase_slug:
                blockers.append(WorkflowBlocker(record, "task", owned_phase, task))
            else:
                blockers.append(WorkflowBlocker(record, "phase", owned_phase))
    return blockers


def blocked_tasks(items: list[Record], blockers: list[WorkflowBlocker]) -> set[str]:
    blocked = {blocker.task for blocker in blockers if blocker.task is not None}
    if not blocked:
        return blocked
    dependents: dict[str, list[str]] = {}
    for item in items:
        for dependency in dependencies(item):
            dependents.setdefault(dependency, []).append(item["subject"])
    pending = list(blocked)
    while pending:
        for dependent in dependents.get(pending.pop(), []):
            if dependent not in blocked:
                blocked.add(dependent)
                pending.append(dependent)
    return blocked
