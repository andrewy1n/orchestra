from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path

from orchestra.canon.errors import RecordShapeError
from orchestra.canon.fields import record_optional_text_list
from orchestra.canon.payload_view import payload_field
from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections, body_subsections
from orchestra.canon.types import Record
from orchestra.conductor.phases.progress.close import parse_architecture_updates
from orchestra.conductor.phases.progress.repo_facts import build_repo_facts_result
from orchestra.conductor.verification.path_match import is_protected
from orchestra.conductor.verification.review.trust_surface import trust_surface_patterns
from orchestra.config.project_config import ProjectConfig, ProjectConfigError
from orchestra.score.lookups import live_work_items
from orchestra.score.planning.analyze import analyze_phase
from orchestra.score.planning.artifacts import load_verified_blueprint_artifacts
from orchestra.score.planning.blueprint import (
    contract_requirements,
    current_blueprint_record,
    parse_tour,
    read_blueprint,
)
from orchestra.score.planning.contract_rules import contract_rule_problems, parse_touchpoints
from orchestra.score.planning.idea_origin import (
    missing_origin_pins,
    newer_revisions,
    origin_ideas,
)
from orchestra.score.planning.phase import current_phase_model, landing_base_ref
from orchestra.score.planning.phase_shape import shape_warnings
from orchestra.score.planning.templates import (
    ARCHITECTURE_SECTION,
    WORK_ITEM_APPROACH,
    blueprint_at,
    childless_sections,
    latest_template_version,
    parent_sections,
    supported_template_version,
)
from orchestra.score.planning.work_item import read_work_item, work_item_slug_problem
from orchestra.tools.git import Git
from orchestra.tuner.catalog.scope import paths_in_scope

BLUEPRINT_SECTIONS: Mapping[str, tuple[str, ...]] = parent_sections(
    blueprint_at(latest_template_version())
)


def _template_problems(body: str, version: int) -> list[str]:
    template = blueprint_at(version)
    sections = body_sections(body)
    problems: list[str] = []
    bare_sections = childless_sections(template)
    for name, parts in parent_sections(template).items():
        text = sections.get(name, "")
        if not text:
            problems.append(f"blueprint: missing section ## {name}")
        found = body_subsections(text)
        problems.extend(
            f"blueprint: missing section ### {part} under ## {name}"
            for part in parts
            if part not in found
            or (not found[part] and (version == 1 or part not in {"Dependents", "Open questions"}))
        )
        problems.extend(
            f"blueprint: ### {bare} must be a ## section, not part of ## {name}"
            for bare in bare_sections
            if bare in found
        )
    problems.extend(
        f"blueprint: missing section ## {bare}" for bare in bare_sections if not sections.get(bare)
    )
    return problems


def _work_item_problems(
    records: Sequence[Record], phase: str, requirements: tuple[str, ...]
) -> list[str]:
    items = live_work_items(phase, records)
    if not items:
        return ["work items: the phase has none"]
    problems: list[str] = []
    carried: set[str] = set()
    for record in sorted(items, key=lambda item: item["subject"]):
        item = read_work_item(record)
        name = f"work item {item.subject}"
        if problem := work_item_slug_problem(item.subject):
            problems.append(problem)
        if not body_sections(record.get("body") or "").get(WORK_ITEM_APPROACH):
            problems.append(f"{name}: missing section ## {WORK_ITEM_APPROACH}")
        if not item.requirements:
            problems.append(f"{name}: missing field requirements")
        if "depends_on" not in item.plan_fields():
            problems.append(f"{name}: missing field depends_on")
        if requirements:
            problems.extend(
                f"{name}: unknown requirement {requirement}"
                for requirement in item.requirements
                if requirement not in requirements
            )
        carried.update(item.requirements)
    problems.extend(
        f"work items: no work item carries {requirement}"
        for requirement in requirements
        if requirement not in carried
    )
    return problems


def _origin_findings(
    records: Sequence[Record], phase: str, blueprint: Record
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Blocking problems and notices about the research that origin ideas pin."""
    model = current_phase_model(phase, records)
    if model is None:
        return (), ()
    ideas = origin_ideas(records, phase, model.milestone)
    pins = record_optional_text_list(blueprint, "artifact_pins")
    problems: list[str] = []
    notices: list[str] = []
    for missing in missing_origin_pins(ideas, pins, blueprint=blueprint, phase=model.record):
        text = f"origin idea {missing.idea} pins {missing.pin}, which the blueprint lacks"
        if missing.blocks:
            problems.append(f"blueprint: {text}")
        else:
            notices.append(f"{text}; the idea or the phase changed after the blueprint")
    notices.extend(
        f"pinned revision {found.pin} of {found.subject} has a newer revision {found.latest}; "
        "the plan does not use it"
        for found in newer_revisions(records, ideas, pins)
    )
    return tuple(problems), tuple(notices)


def _version_2_problems(
    records: Sequence[Record],
    phase: str,
    root: Path,
    body: str,
    base_revision: str | None,
    version: int,
) -> tuple[list[str], ProjectConfig | None]:
    result = build_repo_facts_result(records, phase, root, base_revision=base_revision)
    items = live_work_items(phase, records)
    if isinstance(result.facts, str):
        return [
            result.facts,
            *contract_rule_problems(body, None, items, version=version),
        ], result.config
    return contract_rule_problems(body, result.facts, items, version=version), result.config


def _has_tour_reason(contract: str) -> bool:
    section = body_subsections(contract).get("Demonstrations")
    if section is None:
        return False
    return re.fullmatch(r"none:[ \t]+\S.*", section.strip(), re.IGNORECASE) is not None


def _version_3_tour_problems(body: str, config: ProjectConfig) -> list[str]:
    sections = body_sections(body)
    contract = sections.get("Contract", "")
    declared = parse_tour(contract)
    if isinstance(declared, str):
        return []
    if declared is not None and config.review.tour is None:
        return [
            "blueprint: ### Demonstrations declares UI scenarios but [review.tour] "
            "is missing from orchestra.toml"
        ]
    if declared is not None or config.review.tour is None:
        return []
    visual = config.review.visual
    check = config.checks.get(visual.check) if visual is not None else None
    if visual is None or check is None:
        return []
    plan = body_subsections(sections.get("Implementation Plan", ""))
    touchpoints, _ = parse_touchpoints(plan.get("Touchpoints", ""))
    scoped = [path for _, _, path in touchpoints if paths_in_scope(check.scope, [path])]
    if not scoped or _has_tour_reason(contract):
        return []
    section = body_subsections(contract).get("Demonstrations", "")
    if not section.strip():
        return []
    return [
        "blueprint: ### Demonstrations needs UI scenarios or none: <reason>; "
        f"touchpoint {scoped[0]} is in the scope of review.visual.check {visual.check}"
    ]


def blueprint_problems(
    records: Sequence[Record],
    phase: str,
    root: Path,
    *,
    project: Project | None = None,
    base_revision: str | None = None,
) -> tuple[str, ...]:
    """Missing sections and fields come back together; a malformed value raises."""
    record = current_blueprint_record(records, phase)
    if record is None:
        return (f"blueprint: no active score:blueprint for phase {phase!r}",)
    body = record.get("body") or ""
    sections = body_sections(body)
    listed = body_subsections(sections.get("Contract", "")).get("Requirements", "")
    requirements = tuple(requirement for requirement, _ in contract_requirements(listed))
    version = supported_template_version(payload_field(record, "template_version"))
    problems: list[str] = []
    if version is None:
        problems.append("blueprint: template_version is missing or unknown")
    else:
        problems.extend(_template_problems(body, version))
        config: ProjectConfig | None = None
        if version >= 2:
            version_2_problems, config = _version_2_problems(
                records, phase, root, body, base_revision, version
            )
            problems.extend(version_2_problems)
        if version >= 3 and config is not None:
            problems.extend(_version_3_tour_problems(body, config))
    if listed and not requirements:
        problems.append("blueprint: ### Requirements defines no requirement")
    problems.extend(_work_item_problems(records, phase, requirements))
    problems.extend(_origin_findings(records, phase, record)[0])
    if version is None or problems:
        return tuple(dict.fromkeys(problems))
    parse_architecture_updates(sections[ARCHITECTURE_SECTION])
    blueprint = read_blueprint(record)
    artifact_root = root
    if version >= 2 and not blueprint.artifact_pins:
        artifact_root = Git(root).find_root() or root
    load_verified_blueprint_artifacts(artifact_root, blueprint, project=project)
    return tuple(
        f"blueprint: {requirement} is not defined under ### Requirements"
        for requirement in blueprint.requirements
        if requirement not in requirements
    )


def blueprint_notices(records: Sequence[Record], phase: str, root: Path) -> tuple[str, ...]:
    """Report planned trust-surface edits and analysis warnings for blueprint check."""
    base = landing_base_ref(current_phase_model(phase, records))
    try:
        patterns = list(trust_surface_patterns(root, base))
    except (OSError, ProjectConfigError) as exc:
        raise ProjectConfigError(f"cannot read trust surface at base {base!r}: {exc}") from exc

    notices: list[str] = []
    record = current_blueprint_record(records, phase)
    if record is not None:
        notices.extend(_origin_findings(records, phase, record)[1])
        plan = body_sections(record.get("body") or "").get("Implementation Plan", "")
        for raw in body_subsections(plan).get("Touchpoints", "").splitlines():
            parts = raw.split(maxsplit=1)
            if len(parts) != 2 or parts[0] not in ("-", "*"):
                continue
            path = parts[1]
            declaration = path.split(maxsplit=1)
            if len(declaration) == 2 and declaration[0] in ("edit", "new"):
                path = declaration[1]
            if path.startswith("`"):
                quoted, closing, _ = path[1:].partition("`")
                path = quoted if closing else ""
            if path and is_protected(path, patterns):
                notices.append(f"trust-surface touchpoint: {path}")
    for warning in shape_warnings(records, phase):
        detail = (
            f"reason: {warning.reason}" if warning.reason else "no reason in ### Local decisions"
        )
        notices.append(f"shape warning {warning.id}: {warning.message}; {detail}")
    try:
        notices.extend(
            f"{finding.code}: {finding.subject}: {finding.message}"
            for finding in analyze_phase(records, phase).findings
            if finding.severity == "warning"
        )
    except RecordShapeError as exc:
        notices.append(f"analysis unavailable: {exc}")
    return tuple(notices)
