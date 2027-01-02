"""Build a lane repair brief from the Locked Contract and recorded failures."""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from pathlib import Path

from orchestra.canon.check_run import CHECK_RUN_TYPE, CheckRun, check_run_repair, read_check_run
from orchestra.canon.field_values import field_value
from orchestra.canon.payload_view import payload_field_equals
from orchestra.canon.project import Project
from orchestra.canon.sections import body_section
from orchestra.canon.types import JsonValue, Record
from orchestra.conductor.verification.evidence.head_evidence import (
    is_review_run,
    phase_review_runs,
)
from orchestra.conductor.verification.evidence.revision import revision_matches
from orchestra.conductor.verification.repair_pass import (
    RepairPass,
    is_review_failure,
    phase_repair_passes,
    review_check_ids,
)
from orchestra.conductor.verification.review.reviewer import (
    ReviewerFinding,
    finding_fingerprint,
    parse_recorded_review,
)
from orchestra.config.project_config import load_project_config
from orchestra.score.lookups import corrected_ids, current_phase, latest_record
from orchestra.score.planning.artifacts import (
    load_verified_blueprint_artifacts,
    render_pinned_artifacts,
)
from orchestra.score.planning.blueprint import (
    Blueprint,
    current_blueprint,
    filter_contract_for_requirements,
)
from orchestra.score.planning.standing_constraint import (
    StandingConstraint,
    read_standing_constraint,
    render_standing_constraint,
)
from orchestra.tuner.evidence.record_facts import finding_facts

ArchitectureContext = Callable[[Sequence[Record], Sequence[str]], tuple[str, frozenset[str]]]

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
    architecture_context: ArchitectureContext,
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
    pinned = _pinned_section(work, blueprint, project)
    if pinned:
        sections.append(pinned)
    architecture = _architecture_section(records, blueprint, touches, architecture_context)
    if architecture:
        sections.append(architecture)
    sections.append(_prior_section(records, phase, work))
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


def _header(phase: str, lane: str | None) -> str:
    title = f"# Repair brief: {phase}" if lane is None else f"# Repair brief: {phase} ({lane})"
    return "\n".join(
        [
            title,
            "",
            "Fix the failures in this lane without weakening or altering the Locked Contract.",
            "",
            "A finding can be one example of a wider defect. For each review finding:",
            "",
            "1. In one sentence, name the rule that the code breaks.",
            "2. Search the code that this phase adds or changes, and its callers, for every place "
            "that can break the same rule. Include other entry points, failure paths and states.",
            "3. Fix every instance in this lane. Add a test that covers the rule, not only the "
            "reported example.",
            "4. In your report, give the rule and the places you checked. Report each instance "
            "outside this lane and do not edit it.",
            "",
            "Make no change that is unrelated to a failure or to its rule.",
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
    corrected = corrected_ids(records, snapshot=False)
    reviews = {run.id for run in phase_review_runs(records, phase) if run.result == "fail"}
    blocks = [
        _finding_block(record)
        for record in records
        if record["id"] not in corrected and _open_phase_finding(record, phase)
    ]
    blocks.extend(
        _check_run_block(record)
        for record in records
        if record["id"] not in corrected and _failing_phase_check_run(record, phase, reviews)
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


def _failing_phase_check_run(record: Record, phase: str, reviews: set[str]) -> bool:
    if record["record_type"] != CHECK_RUN_TYPE:
        return False
    if record["id"] in reviews:
        return True
    if check_run_repair(record):
        run = read_check_run(record)
        return run.phase == phase and not is_review_run(run) and run.result == "fail"
    subject = record["subject"]
    if subject != phase and not subject.startswith(f"{phase}:"):
        return False
    run = read_check_run(record)
    return not is_review_run(run) and run.result == "fail"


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
    run = read_check_run(record)
    revision = run.revision or record["revision"]
    lines = [
        f"- **subject**: `{record['subject']}`",
        f"  - **revision**: `{revision}`",
        f"  - **result**: `{run.result}`",
    ]
    body = record.get("body")
    full = body.strip() if is_review_run(run) and isinstance(body, str) else ""
    snippet = full or _body_snippet(record)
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


def _pinned_section(work: Path, blueprint: Blueprint | None, project: Project) -> str:
    if blueprint is None:
        return ""
    rendered = render_pinned_artifacts(
        load_verified_blueprint_artifacts(work, blueprint, project=project)
    )
    if not rendered:
        return ""
    return f"## Pinned Artifacts\n\n{rendered}"


def _architecture_section(
    records: Sequence[Record],
    blueprint: Blueprint | None,
    touches: Sequence[str],
    architecture_context: ArchitectureContext,
) -> str:
    constraint_ids = () if blueprint is None else blueprint.standing_constraints
    rendered = ""
    rendered_ids: frozenset[str] = frozenset[str]()
    if touches:
        rendered, rendered_ids = architecture_context(records, touches)
        rendered = rendered.strip()
    if not rendered and not constraint_ids:
        return ""
    parts: list[str] = []
    if rendered:
        parts.append(rendered)
    for constraint in read_pinned_constraints(records, constraint_ids):
        if constraint.id in rendered_ids:
            continue
        parts.append(render_standing_constraint(constraint))
    if not parts:
        return ""
    return "## Architecture Context\n\n" + "\n\n".join(parts)


def _prior_section(records: Sequence[Record], phase: str, work: Path) -> str:
    passes = phase_repair_passes(records, phase)
    lines = ["## Prior Repair Passes", ""]
    if not passes:
        lines.append("_None._")
        return "\n".join(lines)
    lines.extend(
        [
            "Compare the current failures with these earlier rounds. "
            "Fix the shared cause, not only the latest case.",
            "",
        ]
    )
    review_checks = review_check_ids(load_project_config(work))
    reviews = phase_review_runs(records, phase)
    lines.append("\n\n".join(_prior_round(repair, reviews, review_checks) for repair in passes))
    return "\n".join(lines)


def _prior_round(
    repair: RepairPass, reviews: Sequence[CheckRun], review_checks: Collection[str]
) -> str:
    findings: list[str] = []
    others: list[str] = []
    for fingerprint in repair.failure_fingerprints:
        check_id, _, digest = fingerprint.removeprefix("check:").partition(":")
        if digest and is_review_failure(fingerprint, review_checks):
            findings.extend(_earlier_findings(reviews, repair.base_revision, check_id, digest))
        else:
            others.append(fingerprint.removeprefix("check:"))
    lines = [
        f"### Round {repair.round} ({repair.outcome})",
        "",
        f"- **revisions**: `{repair.base_revision}..{repair.result_revision}`",
        f"- **lanes**: {_listed(repair.lanes)}",
        f"- **commits**: {_listed(repair.commits)}",
        f"- **failure_fingerprints**: {_listed(repair.failure_fingerprints)}",
        f"- **addressed**: {_listed(repair.addressed)}",
        f"- **other_failures**: {_listed(others)}",
        "",
        repair.summary,
    ]
    if findings:
        lines.extend(["", "#### Repaired review findings", "", *findings])
    if repair.report:
        lines.extend(["", "#### Report of the repair job", "", repair.report])
    return "\n".join(lines)


def _earlier_findings(
    reviews: Sequence[CheckRun], revision: str, check_id: str, digest: str
) -> list[str]:
    for run in reversed(reviews):
        if run.check_name != check_id or not revision_matches(run.revision, revision):
            continue
        matched = [
            finding
            for finding in parse_recorded_review(run.record.get("body") or "")["findings"]
            if finding.get("blocking") and finding_fingerprint(finding) == digest
        ]
        if matched:
            return [_earlier_finding(finding) for finding in matched]
    return [f"- `check:{check_id}:{digest}`: the text of this finding is not available."]


def _earlier_finding(finding: ReviewerFinding) -> str:
    return "\n".join(
        [
            f"- **task**: {finding['task']}",
            f"  - **kind**: {finding['kind']}",
            f"  - **observed**: {finding['observed']}",
            f"  - **locations**: {_listed(finding.get('locations', []))}",
        ]
    )


def _listed(items: Sequence[str]) -> str:
    return ", ".join(items) if items else "_none_"
