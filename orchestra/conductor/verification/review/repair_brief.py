"""Build a lane repair brief from the Locked Contract and recorded failures."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

from orchestra.canon.field_values import field_value
from orchestra.canon.payload_view import payload_field_equals
from orchestra.canon.project import Project
from orchestra.canon.sections import body_section
from orchestra.canon.types import JsonValue, Record
from orchestra.conductor.verification.repair_pass import phase_repair_passes
from orchestra.score.lookups import current_phase, direct_corrected_ids, latest_record
from orchestra.score.planning.artifacts import load_pinned_artifacts, render_pinned_artifacts
from orchestra.score.planning.blueprint import (
    Blueprint,
    current_blueprint,
    filter_contract_for_requirements,
)
from orchestra.score.planning.standing_constraint import (
    StandingConstraint,
    read_standing_constraint,
)
from orchestra.tuner.evidence.record_facts import check_run_facts, finding_facts

ArchitectureContext = Callable[[Sequence[Record], Sequence[str]], str]

_FAILURE_RESULTS = frozenset({"fail", "failed", "error"})
_SNIPPET_LIMIT = 400


def build_repair_brief(
    project: Project,
    work: Path,
    *,
    phase: str,
    lane: str | None = None,
    touches: Sequence[str] = (),
    requirements: Sequence[str] = (),
    failures_text: str | None = None,
    failures_data: JsonValue | None = None,
    architecture_context: ArchitectureContext | None = None,
) -> str:
    """Assemble the repair brief for one phase lane.

    The Locked Contract is included in full unless ``requirements`` names the
    subset to keep. Supplied failures replace store findings for this lane.
    """
    records = project.records()
    if current_phase(phase, records) is None:
        raise ValueError(f"phase {phase!r} not found")
    blueprint = current_blueprint(records, phase)
    sections = [
        _header(phase, lane),
        _lane_territory(touches),
        _failures_section(records, phase, failures_text, failures_data),
        _contract_section(records, phase, blueprint, requirements),
    ]
    pinned = _pinned_section(work, blueprint)
    if pinned:
        sections.append(pinned)
    architecture = _architecture_section(records, blueprint, touches, architecture_context)
    if architecture:
        sections.append(architecture)
    sections.append(_prior_section(records, phase))
    return "\n\n".join(sections) + "\n"


def read_pinned_constraints(
    records: Sequence[Record], constraint_ids: Sequence[str]
) -> tuple[StandingConstraint, ...]:
    """Resolve pinned standing-constraint ids, failing when one is absent."""
    by_id = {record["id"]: record for record in records}
    resolved: list[StandingConstraint] = []
    for constraint_id in constraint_ids:
        record = by_id.get(constraint_id)
        if record is None:
            raise RuntimeError(f"pinned standing constraint {constraint_id!r} is missing")
        resolved.append(read_standing_constraint(record))
    return tuple(resolved)


def render_standing_constraint(constraint: StandingConstraint) -> str:
    """Render one standing constraint with its name, rule, check, and basis."""
    return "\n".join(
        [
            f"### {constraint.name}",
            "",
            f"- **id**: `{constraint.id}`",
            f"- **area**: {constraint.area}",
            f"- **rule**: {constraint.rule}",
            f"- **check**: {constraint.check}",
            f"- **basis**: {constraint.basis}",
        ]
    )


def _header(phase: str, lane: str | None) -> str:
    title = f"# Repair brief: {phase}" if lane is None else f"# Repair brief: {phase} ({lane})"
    return "\n".join(
        [
            title,
            "",
            "Fix only the failures in this lane without weakening or altering the Locked Contract.",
        ]
    )


def _lane_territory(touches: Sequence[str]) -> str:
    lines = ["## Lane Territory", ""]
    if touches:
        lines.extend(f"- `{path}`" for path in touches)
        lines.extend(["", "Edit only within this territory."])
    else:
        lines.append("_Full phase branch (single lane)._")
    return "\n".join(lines)


def _failures_section(
    records: Sequence[Record],
    phase: str,
    failures_text: str | None,
    failures_data: JsonValue | None,
) -> str:
    if failures_data is not None:
        body = _format_failure_value(failures_data).strip() or "_None recorded._"
    elif failures_text is not None:
        body = failures_text.rstrip("\n") or "_None recorded._"
    else:
        body = _store_failures(records, phase)
    return f"## Failures & Blocking Findings\n\n{body}"


def _scalar(value: JsonValue) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return str(value)
    return ""


def _format_failure_value(value: JsonValue, indent: int = 0) -> str:
    pad = "  " * indent
    if isinstance(value, dict):
        if not value:
            return f"{pad}_None recorded._"
        lines: list[str] = []
        for key, item in value.items():
            if isinstance(item, (dict, list)):
                lines.append(f"{pad}- **{key}**:")
                nested = _format_failure_value(item, indent + 1)
                if nested:
                    lines.append(nested)
            else:
                lines.append(f"{pad}- **{key}**: {_scalar(item)}")
        return "\n".join(lines)
    if isinstance(value, list):
        if not value:
            return f"{pad}_None recorded._"
        lines = []
        for item in value:
            if isinstance(item, (dict, list)):
                lines.append(_format_failure_value(item, indent + 1))
            else:
                lines.append(f"{pad}- {_scalar(item)}")
        return "\n".join(lines)
    return f"{pad}{_scalar(value)}"


def _store_failures(records: Sequence[Record], phase: str) -> str:
    corrected = direct_corrected_ids(records)
    blocks = [
        _finding_block(record)
        for record in records
        if record["id"] not in corrected and _open_phase_finding(record, phase)
    ]
    blocks.extend(
        _check_run_block(record)
        for record in records
        if record["id"] not in corrected and _failing_phase_check_run(record, phase)
    )
    if not blocks:
        return "_None recorded._"
    return "\n\n".join(blocks)


def _open_phase_finding(record: Record, phase: str) -> bool:
    return (
        record["record_type"] == "tuner:finding"
        and record["lifecycle_state"] == "asserted"
        and payload_field_equals(record, "phase", phase)
    )


def _failing_phase_check_run(record: Record, phase: str) -> bool:
    if record["record_type"] != "tuner:check-run":
        return False
    result = field_value(record, "result")
    if not isinstance(result, str) or result not in _FAILURE_RESULTS:
        return False
    subject = record["subject"]
    if subject == phase or subject.startswith(f"{phase}:"):
        return True
    return payload_field_equals(record, "phase", phase)


def _finding_block(record: Record) -> str:
    facts = finding_facts(record)
    basis = field_value(record, "basis")
    basis_text = basis if isinstance(basis, str) else ""
    return "\n".join(
        [
            f"- **claim**: {facts.claim}",
            f"  - **basis**: {basis_text}",
            f"  - **needs**: {facts.needs}",
        ]
    )


def _body_snippet(record: Record) -> str:
    body = record.get("body")
    text = body.strip() if isinstance(body, str) else ""
    if len(text) <= _SNIPPET_LIMIT:
        return text
    return text[:_SNIPPET_LIMIT].rstrip() + "…"


def _check_run_block(record: Record) -> str:
    facts = check_run_facts(record)
    revision = facts.revision or record["revision"]
    lines = [
        f"- **subject**: `{record['subject']}`",
        f"  - **revision**: `{revision}`",
        f"  - **result**: `{facts.result}`",
    ]
    snippet = _body_snippet(record)
    if snippet:
        lines.extend(["", snippet])
    return "\n".join(lines)


def _contract_section(
    records: Sequence[Record],
    phase: str,
    blueprint: Blueprint | None,
    requirements: Sequence[str],
) -> str:
    lines = ["## Locked Contract", ""]
    if blueprint is None:
        lines.append(_fallback_contract(records, phase))
    else:
        lines.append(
            f"**domain**: {blueprint.domain}; **contract_sha256**: `{blueprint.contract_sha256}`"
        )
        lines.extend(["", filter_contract_for_requirements(blueprint.contract, requirements)])
    return "\n".join(lines)


def _fallback_contract(records: Sequence[Record], phase: str) -> str:
    spec = latest_record(
        record
        for record in records
        if record["record_type"] == "score:specification"
        and record["lifecycle_state"] == "active"
        and payload_field_equals(record, "phase", phase)
    )
    if spec is not None:
        text = _requirements_section(spec)
        if text:
            return text
    phase_record = current_phase(phase, records)
    if phase_record is not None:
        text = _requirements_section(phase_record)
        if text:
            return text
    return "_No active blueprint._"


def _requirements_section(record: Record) -> str:
    body = record.get("body")
    if not isinstance(body, str):
        return ""
    return body_section(body, "Requirements")


def _pinned_section(work: Path, blueprint: Blueprint | None) -> str:
    if blueprint is None or not blueprint.artifacts:
        return ""
    rendered = render_pinned_artifacts(load_pinned_artifacts(work, blueprint.artifacts))
    if not rendered:
        return ""
    return f"## Pinned Artifacts\n\n{rendered}"


def _architecture_section(
    records: Sequence[Record],
    blueprint: Blueprint | None,
    touches: Sequence[str],
    architecture_context: ArchitectureContext | None,
) -> str:
    show_context = architecture_context is not None and bool(touches)
    constraint_ids = () if blueprint is None else blueprint.standing_constraints
    if not show_context and not constraint_ids:
        return ""
    parts: list[str] = []
    rendered = ""
    if show_context and architecture_context is not None:
        rendered = architecture_context(records, touches).strip()
        if rendered:
            parts.append(rendered)
    for constraint in read_pinned_constraints(records, constraint_ids):
        if f"**{constraint.name}** (area: {constraint.area})" in rendered:
            continue
        parts.append(render_standing_constraint(constraint))
    if not parts:
        return ""
    return "## Architecture Context\n\n" + "\n\n".join(parts)


def _prior_section(records: Sequence[Record], phase: str) -> str:
    passes = phase_repair_passes(records, phase)
    lines = ["## Prior Repair Passes", ""]
    if not passes:
        lines.append("_None._")
        return "\n".join(lines)
    blocks: list[str] = []
    for repair in passes:
        blocks.append(
            "\n".join(
                [
                    f"### Round {repair.round} ({repair.outcome})",
                    "",
                    f"- **base_revision**: `{repair.base_revision}`",
                    f"- **result_revision**: `{repair.result_revision}`",
                    f"- **lanes**: {_listed(repair.lanes)}",
                    f"- **commits**: {_listed(repair.commits)}",
                    f"- **failure_fingerprints**: {_listed(repair.failure_fingerprints)}",
                    f"- **addressed**: {_listed(repair.addressed)}",
                    "",
                    repair.summary,
                ]
            )
        )
    lines.append("\n\n".join(blocks))
    return "\n".join(lines)


def _listed(items: Sequence[str]) -> str:
    return ", ".join(items) if items else "_none_"
