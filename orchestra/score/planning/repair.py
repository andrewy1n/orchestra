from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from orchestra.canon.check_run import CHECK_RUN_TYPE, read_check_run
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.field_values import field_value
from orchestra.canon.fields import record_optional_text, record_required_text
from orchestra.canon.index import RecordIndex
from orchestra.canon.lifecycle import is_inactive
from orchestra.canon.sections import body_sections
from orchestra.canon.types import JsonObject, Record

REPAIR_TYPE = "score:repair"
PHASE_TYPE = "score:phase"
PROOF_METHODS = ("regression", "repeat-run", "visual", "performance", "other")
NO_FIX_RESOLUTIONS = ("cannot-reproduce", "duplicate", "works-as-intended", "wont-fix")
PYTHON_TEST_ID = re.compile(r"[^\s:]+\.py(?:::[^\s:\[\]]+)+(?:\[[^\r\n]+\])?")


@dataclass(frozen=True)
class Repair:
    subject: str
    title: str
    source: str
    effort: str | None
    area: str | None
    observed: str
    expected: str
    repro: str | None
    cause: str | None
    proof: str
    regression_test: str | None
    exception: str | None
    exception_approved_by: str | None
    resolution: str | None
    resolution_reason: str | None
    duplicate_of: str | None
    recurrence_of: str | None
    merge_commit: str | None
    record: Record


def read_repair(record: Record) -> Repair:
    sections = body_sections(record.get("body") or "")
    for name in ("Observed", "Expected"):
        if not sections.get(name):
            raise RecordShapeError(record["id"], name, "missing required section")
    return Repair(
        subject=record["subject"],
        title=record_required_text(record, "title"),
        source=record_required_text(record, "source"),
        effort=record_optional_text(record, "effort"),
        area=record_optional_text(record, "area"),
        observed=sections["Observed"],
        expected=sections["Expected"],
        repro=record_optional_text(record, "repro"),
        cause=record_optional_text(record, "cause"),
        proof=record_optional_text(record, "proof") or "regression",
        regression_test=record_optional_text(record, "regression_test"),
        exception=record_optional_text(record, "exception"),
        exception_approved_by=record_optional_text(record, "exception_approved_by"),
        resolution=record_optional_text(record, "resolution"),
        resolution_reason=record_optional_text(record, "resolution_reason"),
        duplicate_of=record_optional_text(record, "duplicate_of"),
        recurrence_of=record_optional_text(record, "recurrence_of"),
        merge_commit=record_optional_text(record, "merge_commit"),
        record=record,
    )


def repair_errors(
    record: Record | JsonObject,
    referrers: Callable[[str, str, str], list[Record]],
    get_record: Callable[[str], Record | None] | None,
) -> list[str]:
    errors: list[str] = []
    body = record.get("body")
    sections = body_sections(body if isinstance(body, str) else "")
    for name in ("Observed", "Expected"):
        if not sections.get(name):
            errors.append(f"missing required section {name!r}")
    for field, value in (
        ("title", field_value(record, "title")),
        ("source", field_value(record, "source")),
        ("exception", field_value(record, "exception")),
        ("exception_approved_by", field_value(record, "exception_approved_by")),
        ("resolution_reason", field_value(record, "resolution_reason")),
    ):
        if isinstance(value, str) and not value.strip():
            errors.append(f"{field} must be non-empty")
    if bool(field_value(record, "effort")) == bool(field_value(record, "area")):
        errors.append("a repair needs exactly one of effort or area")
    test = field_value(record, "regression_test")
    if isinstance(test, str) and not PYTHON_TEST_ID.fullmatch(test):
        errors.append("regression_test must be one Python test ID")
    if bool(field_value(record, "exception")) != bool(field_value(record, "exception_approved_by")):
        errors.append("exception and exception_approved_by must be supplied together")
    resolution = field_value(record, "resolution")
    if resolution == "duplicate" and not field_value(record, "duplicate_of"):
        errors.append("duplicate resolution needs duplicate_of")
    if field_value(record, "duplicate_of") and resolution != "duplicate":
        errors.append("duplicate_of needs a duplicate resolution")
    if resolution in NO_FIX_RESOLUTIONS and not field_value(record, "resolution_reason"):
        errors.append("resolution needs resolution_reason")
    subject = record.get("subject")
    for field, link in (
        ("duplicate_of", field_value(record, "duplicate_of")),
        ("recurrence_of", field_value(record, "recurrence_of")),
    ):
        if subject and link == subject:
            errors.append(f"{field} must name another repair")
    repro = field_value(record, "repro")
    if isinstance(repro, str) and get_record is not None:
        run = get_record(repro)
        if run is not None and field_value(run, "result") != "fail":
            errors.append("repro must name a failed check-run")
    if resolution and isinstance(subject, str):
        for phase in referrers(PHASE_TYPE, "repairs", subject):
            if phase["lifecycle_state"] == "planned":
                errors.append(
                    f"resolution would close repair {subject!r} on planned phase {phase['subject']!r}"
                )
    return errors


def phase_repair_errors(
    phase: Record | JsonObject,
    resolve_subject: Callable[[str, str], Record | None],
    referrers: Callable[[str, str, str], list[Record]],
) -> list[str]:
    slugs = field_value(phase, "repairs")
    if not isinstance(slugs, list) or is_inactive(phase.get("lifecycle_state")):
        return []
    errors: list[str] = []
    relationships = phase.get("relationships")
    supersedes = relationships.get("supersedes") if isinstance(relationships, dict) else None
    replaced = supersedes if isinstance(supersedes, list) else []
    seen: set[str] = set()
    for slug in slugs:
        if not isinstance(slug, str):
            continue
        if slug in seen:
            errors.append(f"repairs repeats {slug!r}")
            continue
        seen.add(slug)
        repair = resolve_subject(REPAIR_TYPE, slug)
        if repair is None or is_inactive(repair["lifecycle_state"]):
            errors.append(f"repairs names unknown repair {slug!r}")
        elif phase.get("lifecycle_state") == "planned" and field_value(repair, "resolution"):
            errors.append(f"repairs names closed repair {slug!r} on a planned phase")
        for other in referrers(PHASE_TYPE, "repairs", slug):
            if (
                other["id"] != phase.get("id")
                and other["id"] not in replaced
                and not is_inactive(other["lifecycle_state"])
            ):
                errors.append(f"repairs already links {slug!r} to phase {other['subject']!r}")
    return errors


def linked_repairs(slugs: Sequence[str], records: Sequence[Record]) -> tuple[Repair, ...]:
    if not slugs:
        return ()
    index = RecordIndex(records)
    repairs: list[Repair] = []
    for slug in slugs:
        record = index.resolve_subject(REPAIR_TYPE, slug)
        if record is None or is_inactive(record["lifecycle_state"]):
            raise ValueError(f"cannot read linked repair {slug!r}")
        repairs.append(read_repair(record))
    return tuple(repairs)


def linked_repair_evidence(
    repairs: Sequence[Repair], records: Sequence[Record]
) -> tuple[Record, ...]:
    if not repairs:
        return ()
    by_id = {record["id"]: record for record in records}
    evidence: dict[str, Record] = {}
    for repair in repairs:
        for field, reference, kind in (
            ("repro", repair.repro, CHECK_RUN_TYPE),
            ("cause", repair.cause, "tuner:finding"),
        ):
            if reference is None:
                continue
            record = by_id.get(reference)
            if record is None or record["record_type"] != kind:
                raise ValueError(
                    f"cannot read {field} {reference!r} for linked repair {repair.subject!r}"
                )
            evidence[reference] = record
    return tuple(evidence.values())


def _repro_description(reference: str | None, evidence: dict[str, Record]) -> str:
    if reference is None:
        return "None"
    run = read_check_run(evidence[reference])
    description = f"{reference} ({run.result} at {run.revision})"
    if run.runner:
        description += f"\n  Command: {run.runner}"
    return description


def repair_section(repairs: Sequence[Repair], records: Sequence[Record]) -> str:
    if not repairs:
        return ""
    evidence = {record["id"]: record for record in linked_repair_evidence(repairs, records)}
    blocks = ["## Linked repairs"]
    for repair in repairs:
        cause = repair.cause or "None"
        if repair.cause is not None:
            cause += f" — {record_required_text(evidence[repair.cause], 'claim')}"
        blocks.append(
            f"### {repair.subject} — {repair.title}\n\n"
            f"**Observed**\n\n{repair.observed}\n\n"
            f"**Expected**\n\n{repair.expected}\n\n"
            f"- Repro: {_repro_description(repair.repro, evidence)}\n"
            f"- Cause: {cause}\n"
            f"- Proof method: {repair.proof}\n"
            f"- Regression test ID: {repair.regression_test or 'None'}"
        )
    return "\n\n".join(blocks)
