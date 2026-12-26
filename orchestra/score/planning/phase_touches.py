"""Read the file patterns a planned phase claims during delivery."""

from collections.abc import Sequence

from orchestra.canon.sections import body_sections, body_subsections
from orchestra.canon.types import Record
from orchestra.score.lookups import live_work_items
from orchestra.score.planning.blueprint import current_blueprint_record
from orchestra.score.planning.contract_rules import parse_touchpoints
from orchestra.score.planning.touches import TouchPattern, pattern_for, validate_touches

_ALL = (pattern_for("**"),)


def phase_patterns(phase: str, records: Sequence[Record]) -> tuple[TouchPattern, ...]:
    blueprint = current_blueprint_record(records, phase)
    body = blueprint.get("body") if blueprint is not None else None
    if not isinstance(body, str):
        return _ALL
    plan = body_subsections(body_sections(body).get("Implementation Plan", ""))
    if "Touchpoints" not in plan:
        return _ALL
    touchpoints, problems = parse_touchpoints(plan["Touchpoints"])
    if problems:
        return _ALL

    patterns: list[TouchPattern] = []
    for _, kind, path in touchpoints:
        patterns.append(pattern_for(path + "**" if path.endswith("/") else path))
        if kind == "edit" and not path.endswith("/"):
            patterns.append(pattern_for(path + "/**"))
    for item in live_work_items(phase, records):
        validation = validate_touches(item)
        if validation.issues:
            return _ALL
        patterns.extend(validation.patterns)
    return tuple(dict.fromkeys(patterns))
