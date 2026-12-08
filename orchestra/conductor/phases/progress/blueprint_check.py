from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from pathlib import Path

from orchestra.canon.sections import body_sections
from orchestra.canon.types import Record
from orchestra.conductor.phases.progress.close import (
    ARCHITECTURE_SECTION,
    parse_architecture_updates,
)
from orchestra.score.lookups import live_work_items
from orchestra.score.planning.artifacts import load_verified_blueprint_artifacts
from orchestra.score.planning.blueprint import (
    contract_requirements,
    current_blueprint_record,
    read_blueprint,
)
from orchestra.score.planning.work_item import read_work_item

BLUEPRINT_SECTIONS: Mapping[str, tuple[str, ...]] = {
    "Contract": ("Requirements", "Proof intent", "Non-goals"),
    "Implementation Plan": ("Touchpoints", "Local decisions", "Risks and open questions"),
}
_BANNED_PREFIXES = ("fix-", "verify-")
_SUBHEADING = re.compile(r"^### (.+?)\s*$", re.MULTILINE)


def _subsections(section: str) -> dict[str, str]:
    headings = list(_SUBHEADING.finditer(section))
    found: dict[str, str] = {}
    for position, heading in enumerate(headings):
        end = headings[position + 1].start() if position + 1 < len(headings) else len(section)
        found.setdefault(heading.group(1), section[heading.end() : end].strip())
    return found


def _template_problems(body: str) -> list[str]:
    sections = body_sections(body)
    problems: list[str] = []
    for name, parts in BLUEPRINT_SECTIONS.items():
        text = sections.get(name, "")
        if not text:
            problems.append(f"blueprint: missing section ## {name}")
        found = _subsections(text)
        problems.extend(
            f"blueprint: missing section ### {part} under ## {name}"
            for part in parts
            if not found.get(part)
        )
        if ARCHITECTURE_SECTION in found:
            problems.append(
                f"blueprint: ### {ARCHITECTURE_SECTION} must be a ## section, not part of ## {name}"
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
        if item.subject.startswith(_BANNED_PREFIXES):
            problems.append(f"{name}: fix-* and verify-* work items are not allowed")
        if not body_sections(record.get("body") or "").get("Approach"):
            problems.append(f"{name}: missing section ## Approach")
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


def blueprint_problems(records: Sequence[Record], phase: str, root: Path) -> tuple[str, ...]:
    """Missing sections and fields come back together; a malformed value raises."""
    record = current_blueprint_record(records, phase)
    if record is None:
        return (f"blueprint: no active score:blueprint for phase {phase!r}",)
    body = record.get("body") or ""
    sections = body_sections(body)
    listed = _subsections(sections.get("Contract", "")).get("Requirements", "")
    requirements = tuple(requirement for requirement, _ in contract_requirements(listed))
    problems = _template_problems(body)
    if listed and not requirements:
        problems.append("blueprint: ### Requirements defines no requirement")
    problems.extend(_work_item_problems(records, phase, requirements))
    if problems:
        return tuple(problems)
    parse_architecture_updates(sections.get(ARCHITECTURE_SECTION, ""))
    blueprint = read_blueprint(record)
    load_verified_blueprint_artifacts(root, blueprint)
    return tuple(
        f"blueprint: {requirement} is not defined under ### Requirements"
        for requirement in blueprint.requirements
        if requirement not in requirements
    )
