from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import TypeAlias

from orchestra.canon.index import RecordIndex
from orchestra.canon.payload_view import payload_field_equals
from orchestra.canon.project_config import DEFAULT_EXECUTOR_SETTINGS, ExecutorSettings
from orchestra.canon.types import JsonValue, Record
from orchestra.score.lookups import (
    LIVE_WORK_ITEM_STATES,
    current_phase,
    dependencies,
    live_work_items,
    records_of_type,
)
from orchestra.score.planning.executor import (
    ExecutorTask,
    ExecutorWaveError,
    wave_executor,
)
from orchestra.score.planning.oracle_policy import resolve_oracle_policy
from orchestra.score.planning.plan_shape import plan_shape_warnings
from orchestra.score.planning.requirements import (
    acceptance_requirement_ids,
    phase_requirements,
    phase_weight,
    requirement_body_problems,
    requirements_in_body,
)
from orchestra.score.planning.touches import TouchPattern, overlap, validate_touches
from orchestra.score.workflow.workflow_reviews import has_blocking_behavior_question

MARKER = "[NEEDS CLARIFICATION"
_CODE_SPAN = re.compile(r"`[^`]*`")
_COMPOUND = re.compile(r"\band\b|;")

RecordData: TypeAlias = Record


def _payload(record: RecordData) -> Mapping[str, JsonValue]:
    return record["payload"]


def _requirements(record: RecordData) -> list[str]:
    requirements = _payload(record).get("requirements")
    if not isinstance(requirements, list):
        return []
    result: list[str] = []
    for requirement in requirements:
        if isinstance(requirement, str):
            result.append(requirement)
    return result


def _recorded_at(record: RecordData) -> str:
    return record["recorded_at"]


def _body(record: RecordData) -> str:
    return record.get("body", "")


def _subject(record: RecordData) -> str:
    return record["subject"]


def _executor_task(record: RecordData) -> ExecutorTask:
    payload = _payload(record)
    return ExecutorTask(
        subject=_subject(record),
        size=_string(payload.get("size")),
        estimate_minutes=_integer(payload.get("estimate_minutes")),
        executor=_string(payload.get("executor")),
        assignee=_string(payload.get("assignee")),
    )


def _string(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _integer(value: object) -> int | None:
    return value if type(value) is int else None


@dataclass(frozen=True)
class Finding:
    severity: str
    code: str
    subject: str
    message: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


@dataclass
class Report:
    phase: str
    stage: str
    findings: list[Finding] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not any(f.severity == "error" for f in self.findings)


def task_plan_error(records: Sequence[Record], phase: str) -> str | None:
    report = analyze_phase(records, phase, stage="plan")
    errors = [finding.message for finding in report.findings if finding.severity == "error"]
    if errors:
        return "; ".join(errors)
    has_items = bool(live_work_items(phase, records))
    has_acceptances = any(
        record["lifecycle_state"] == "active" and payload_field_equals(record, "phase", phase)
        for record in records_of_type(records, "score:acceptance")
    )
    if phase_weight(list(records), phase) == "light":
        if not has_items:
            return "analyzed task plan requires work-items and active acceptances"
        return None
    if not has_items or not has_acceptances:
        return "analyzed task plan requires work-items and active acceptances"
    return None


def _has_marker(body: str) -> bool:
    return MARKER in _CODE_SPAN.sub("", body)


def analyze_phase(
    records: Sequence[RecordData],
    phase: str,
    stage: str = "plan",
    settings: ExecutorSettings = DEFAULT_EXECUTOR_SETTINGS,
) -> Report:
    if stage not in ("spec", "design", "plan", "close"):
        raise ValueError(f"unknown analysis stage {stage!r}")

    def of_type(record_type: str, *states: str) -> list[RecordData]:
        return [
            r
            for r in records_of_type(records, record_type)
            if _payload(r).get("phase") == phase and r.get("lifecycle_state") in states
        ]

    report = Report(phase=phase, stage=stage)
    light = phase_weight(list(records), phase) == "light"
    specs = of_type("score:specification", "active")
    if not specs and not light:
        report.findings.append(
            Finding(
                "error",
                "active-specification-required",
                phase,
                "an active specification is required to analyze this phase",
            )
        )
        return report
    designs = of_type("score:design", "active")
    items = of_type("score:work-item", *LIVE_WORK_ITEM_STATES)
    acceptances = of_type("score:acceptance", "active")

    def add(severity: str, code: str, subject: str, message: str) -> None:
        report.findings.append(Finding(severity, code, subject, message))

    if light:
        subject = phase
        body_lines = phase_requirements(list(records), phase)
        listed = [rid for rid, _ in body_lines]
        current = current_phase(phase, records)
        documents = [current] if current is not None else []
        for problem in requirement_body_problems(_body(current) if current is not None else ""):
            add("error", "light-requirements-invalid", subject, problem)
    else:
        spec = specs[0]
        subject = _subject(spec)
        listed = _requirements(spec)
        body_lines = requirements_in_body(_body(spec))
        body_ids = [rid for rid, _ in body_lines]
        for rid in listed:
            if rid not in body_ids:
                add(
                    "error",
                    "spec-id-not-in-body",
                    subject,
                    f"{rid} is listed in the specification but absent from ## Requirements",
                )
        for rid in dict.fromkeys(body_ids):
            if rid not in listed:
                add(
                    "error",
                    "body-id-not-in-spec",
                    subject,
                    f"{rid} is in ## Requirements but absent from the specification requirements",
                )
        if stage == "design" and not designs:
            add(
                "error",
                "active-design-required",
                phase,
                "an active design is required to analyze design",
            )
            return report
        documents = [spec] if stage == "spec" else [spec, *designs]

    if stage in ("spec", "design") and has_blocking_behavior_question(list(records), phase):
        add(
            "error",
            "blocking-behavior-question",
            phase,
            "a blocking behavior question keeps the specification unready",
        )

    if stage in ("plan", "close"):
        carried = {rid for item in items for rid in _requirements(item)}
        named = {
            rid for acceptance in acceptances for rid in acceptance_requirement_ids(acceptance)
        }
        for rid in listed:
            if rid not in carried:
                add(
                    "error",
                    "requirement-no-work-item",
                    subject,
                    f"{rid} is carried by no work-item",
                )
            if rid not in named and not light:
                add(
                    "error",
                    "requirement-no-acceptance",
                    subject,
                    f"{rid} is named by no active acceptance",
                )

        items_by_wave: dict[int, list[RecordData]] = {}
        for item in items:
            if item.get("lifecycle_state") != "planned":
                continue
            derived = item.get("derived")
            wave = derived.get("wave") if isinstance(derived, Mapping) else None
            if type(wave) is int:
                items_by_wave.setdefault(wave, []).append(item)
        for wave_items in items_by_wave.values():
            tasks = [_executor_task(item) for item in wave_items]
            try:
                wave_executor(
                    tasks,
                    small_wave_budget_minutes=settings.small_wave_budget_minutes,
                    lone_task_inline_minutes=settings.lone_task_inline_minutes,
                )
                prediction = wave_executor(
                    [
                        ExecutorTask(
                            subject=task.subject,
                            size=task.size,
                            estimate_minutes=task.estimate_minutes,
                            assignee=task.assignee,
                        )
                        for task in tasks
                    ],
                    small_wave_budget_minutes=settings.small_wave_budget_minutes,
                    lone_task_inline_minutes=settings.lone_task_inline_minutes,
                )
            except ExecutorWaveError as exc:
                add("error", "executor-wave-invalid", phase, str(exc))
                continue
            for item, task in zip(wave_items, tasks, strict=True):
                written = task.executor
                if (
                    item["lifecycle_state"] == "planned"
                    and written is not None
                    and written != prediction
                ):
                    add(
                        "warning",
                        "executor-override-differs",
                        _subject(item),
                        f"written executor is {written}; wave-derived executor is {prediction}",
                    )
    source = "the phase body" if light else "the specification"
    for item in items:
        for rid in _requirements(item):
            if rid not in listed:
                add(
                    "error",
                    "work-item-unknown-requirement",
                    _subject(item),
                    f"work-item names {rid}, which {source} does not list",
                )
    phase_record = current_phase(phase, records)
    phase_payload = _payload(phase_record) if phase_record is not None else None
    for acceptance in acceptances:
        try:
            resolve_oracle_policy(_payload(acceptance), phase_payload)
        except ValueError as exc:
            add("error", "oracle-policy-invalid", _subject(acceptance), str(exc))
        ids = acceptance_requirement_ids(acceptance)
        for rid in ids:
            if rid not in listed:
                add(
                    "error",
                    "acceptance-unknown-requirement",
                    _subject(acceptance),
                    f"acceptance names {rid}, which {source} does not list",
                )
        if not light and (len(ids) > 1 or _payload(acceptance).get("requirements")):
            add(
                "error",
                "full-phase-multi-requirement",
                _subject(acceptance),
                "a full-phase acceptance names exactly one requirement",
            )

    for record in documents:
        if _has_marker(_body(record)):
            add(
                "error",
                "clarification-marker",
                _subject(record),
                f"{MARKER}] marker outside a code span",
            )

    for rid, text in body_lines:
        if _COMPOUND.search(_CODE_SPAN.sub("", text)):
            add(
                "warning",
                "compound-requirement",
                subject,
                f"{rid} joins clauses with 'and' or ';'",
            )

    if stage == "plan":
        for warning in plan_shape_warnings(items):
            add("warning", warning.code, warning.subject, warning.message)

    if stage == "close":
        for acceptance in acceptances:
            runs = [
                r
                for r in records
                if r.get("record_type") == "tuner:check-run"
                and _payload(r).get("criterion_id") == acceptance.get("id")
            ]
            if not runs:
                add(
                    "error",
                    "acceptance-no-check-run",
                    _subject(acceptance),
                    f"acceptance {acceptance.get('id')} has no check-run",
                )
                continue
            latest = max(runs, key=_recorded_at)
            result = _payload(latest).get("result")
            if result != "pass":
                add(
                    "error",
                    "acceptance-not-passing",
                    _subject(acceptance),
                    f"acceptance {acceptance.get('id')} latest check-run result is {result!r}, not 'pass'",
                )

    touch_findings = _touch_findings(records, phase)
    report.findings.extend(touch_findings)

    return report


def _touch_findings(records: Sequence[RecordData], phase: str) -> list[Finding]:
    items = sorted(
        (
            record
            for record in records
            if record.get("record_type") == "score:work-item"
            and record.get("lifecycle_state") in ("planned", "in_progress")
            and _payload(record).get("phase") == phase
        ),
        key=lambda record: (record["subject"], record["id"]),
    )
    if not items:
        return []

    index = RecordIndex(records)
    patterns: dict[str, tuple[TouchPattern, ...]] = {}
    findings: list[Finding] = []
    for item in items:
        validation = validate_touches(item)
        for issue in validation.issues:
            findings.append(
                Finding(
                    "error",
                    "touches-invalid",
                    issue.task,
                    f"task {issue.task!r} has invalid touches declaration {issue.declaration!r}: {issue.message}",
                )
            )
        if validation.issues:
            continue
        if not validation.patterns:
            continue
        patterns[item["id"]] = validation.patterns

    for left_index, left in enumerate(items):
        left_patterns = patterns.get(left["id"])
        if not left_patterns:
            continue
        left_wave = left.get("derived", {}).get("wave")
        for right in items[left_index + 1 :]:
            right_patterns = patterns.get(right["id"])
            if not right_patterns:
                continue
            right_wave = right.get("derived", {}).get("wave")
            chained = _direct_dependency(index, left, right)
            if chained and _merge_size(left) and _merge_size(right):
                witness = _touch_overlap(left_patterns, right_patterns)
                if witness is not None:
                    left_declaration, right_declaration, path = witness
                    findings.append(
                        Finding(
                            "warning",
                            "touches-merge-candidate",
                            f"{left['subject']}, {right['subject']}",
                            _overlap_message(
                                left, right, left_declaration, right_declaration, path
                            ),
                        )
                    )
            elif not chained and left_wave is not None and left_wave == right_wave:
                witness = _touch_overlap(left_patterns, right_patterns)
                if witness is not None:
                    left_declaration, right_declaration, path = witness
                    findings.append(
                        Finding(
                            "warning",
                            "touches-overlap",
                            f"{left['subject']}, {right['subject']}",
                            _overlap_message(
                                left, right, left_declaration, right_declaration, path
                            ),
                        )
                    )

    return sorted(findings, key=lambda finding: (finding.code, finding.subject, finding.message))


def _touch_overlap(
    left: tuple[TouchPattern, ...], right: tuple[TouchPattern, ...]
) -> tuple[str, str, str] | None:
    for left_pattern in left:
        for right_pattern in right:
            path = overlap(left_pattern, right_pattern)
            if path is not None:
                return left_pattern.declaration, right_pattern.declaration, path
    return None


def _overlap_message(
    left: RecordData,
    right: RecordData,
    left_declaration: str,
    right_declaration: str,
    path: str,
) -> str:
    return (
        f"{left['subject']} declares {left_declaration!r} and {right['subject']} declares "
        f"{right_declaration!r}; shared path witness: {path!r}"
    )


def _merge_size(record: RecordData) -> bool:
    return _payload(record).get("size") in ("XS", "S")


def _direct_dependency(index: RecordIndex, left: RecordData, right: RecordData) -> bool:
    return _depends_on(index, left, right) or _depends_on(index, right, left)


def _depends_on(index: RecordIndex, source: RecordData, target: RecordData) -> bool:
    for dependency in dependencies(source):
        resolved = index.by_id.get(dependency)
        if resolved is None:
            resolved = index.resolve_subject("score:work-item", dependency)
        if resolved is not None and resolved["id"] == target["id"]:
            return True
    return False
