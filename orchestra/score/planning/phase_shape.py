"""Parse the `## Shape` phase outline section and compute its warnings."""

from __future__ import annotations

import re
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass

from orchestra.canon.lifecycle import OPEN_STAGED_STATES
from orchestra.canon.sections import body_sections, body_subsections
from orchestra.canon.types import Record
from orchestra.score.lookups import current_phases
from orchestra.score.planning.blueprint import current_blueprint_record
from orchestra.score.planning.contract_rules import parse_touchpoints
from orchestra.score.planning.phase import Phase, read_phase
from orchestra.score.planning.touches import overlap, pattern_for
from orchestra.tools.path_pattern import invalid_pattern

SHAPE_HEADING = "Shape"
SIZE_MIN = 1000
SIZE_MAX = 3000

_SHAPE_LINE = re.compile(r"^- (Risk|Size|Files):[ \t]*(.*)$")
_BACKTICK = re.compile(r"`([^`\n]+)`")
_POSITIVE = re.compile(r"^[1-9][0-9]*$")
_KEEP = re.compile(r"^[-*][ \t]+Keep[ \t]+`([^`\n]+)`:[ \t]*(.+)$")


@dataclass(frozen=True)
class Shape:
    present: bool
    risks: tuple[str, ...]
    size: int | None
    files: tuple[str, ...]
    problems: tuple[str, ...]


@dataclass(frozen=True)
class ShapeWarning:
    id: str
    message: str
    reason: str | None = None


def parse_shape(body: str, slug: str = "phase") -> Shape:
    sections = body_sections(body)
    if SHAPE_HEADING not in sections:
        return Shape(False, (), None, (), ())
    risks: list[str] = []
    sizes: list[int] = []
    files: list[str] = []
    problems: list[str] = []
    size_seen = False
    files_seen = False
    prefix = f"phase {slug!r} ## Shape"
    for raw in sections[SHAPE_HEADING].splitlines():
        line = raw.strip()
        if not line:
            continue
        match = _SHAPE_LINE.fullmatch(line)
        if match is None:
            problems.append(f"{prefix} has an invalid line {line!r}")
            continue
        label, value = match.group(1), match.group(2).strip()
        if label == "Risk":
            if not value:
                problems.append(f"{prefix} Risk line {line!r} has no text")
                continue
            risks.append(value)
        elif label == "Size":
            if size_seen:
                problems.append(f"{prefix} has more than one Size line {line!r}")
                continue
            size_seen = True
            if not _POSITIVE.fullmatch(value):
                problems.append(f"{prefix} Size line {line!r} must be a positive whole number")
                continue
            sizes.append(int(value))
        else:
            if files_seen:
                problems.append(f"{prefix} has more than one Files line {line!r}")
                continue
            files_seen = True
            patterns = _BACKTICK.findall(value)
            prose = _BACKTICK.sub("", value).strip(" \t,;")
            if not patterns or prose:
                problems.append(
                    f"{prefix} Files line {line!r} must hold one or more backticked patterns"
                )
                continue
            for pattern in patterns:
                message = invalid_pattern(pattern)
                if message is not None:
                    problems.append(f"{prefix} Files line {line!r}: pattern {pattern!r}: {message}")
                    continue
                files.append(pattern)
    if not risks and not any("Risk line" in problem for problem in problems):
        problems.append(f"{prefix} is missing the Risk line")
    if not size_seen:
        problems.append(f"{prefix} is missing the Size line")
    if not files_seen:
        problems.append(f"{prefix} is missing the Files line")
    return Shape(True, tuple(risks), sizes[0] if sizes else None, tuple(files), tuple(problems))


def shape_warnings(records: Sequence[Record], phase: str) -> tuple[ShapeWarning, ...]:
    target = _phase(phase, records)
    if target is None:
        return ()
    state = target.record["lifecycle_state"]
    shape = parse_shape(target.body, target.subject)
    warnings: list[ShapeWarning] = []
    reasons = _reasons(records, target.subject)
    if target.milestone is not None and state == "planned" and not shape.present:
        warnings.append(
            _warning(
                "shape-missing", "shape-missing", f"phase {target.subject} has no ## Shape", reasons
            )
        )
    if shape.present and not shape.problems:
        if len(shape.risks) > 1:
            warnings.append(
                _warning(
                    "several-risks",
                    "several-risks",
                    f"phase {target.subject} has {len(shape.risks)} Risk lines; keep one major risk",
                    reasons,
                )
            )
        if shape.size is not None:
            if shape.size > SIZE_MAX:
                warnings.append(
                    _warning(
                        "size-outside-target",
                        "size-outside-target",
                        f"phase {target.subject} has Size {shape.size}, above {SIZE_MAX} lines",
                        reasons,
                    )
                )
            elif target.milestone is not None and shape.size < SIZE_MIN:
                warnings.append(
                    _warning(
                        "size-outside-target",
                        "size-outside-target",
                        f"phase {target.subject} has Size {shape.size}, below {SIZE_MIN} lines",
                        reasons,
                    )
                )
    if target.milestone is not None and state in OPEN_STAGED_STATES:
        warnings.extend(_pair_warnings(records, target, shape, reasons))
    return tuple(warnings)


def _warning(warning_id: str, key: str, message: str, reasons: dict[str, str]) -> ShapeWarning:
    return ShapeWarning(warning_id, message, reasons.get(key))


def _phase(slug: str, records: Sequence[Record]) -> Phase | None:
    from orchestra.score.lookups import current_phase

    record = current_phase(slug, records)
    return read_phase(record) if record is not None else None


def _phases(records: Sequence[Record]) -> dict[str, Phase]:
    return {slug: read_phase(record) for slug, record in current_phases(records).items()}


def _reasons(records: Sequence[Record], phase: str) -> dict[str, str]:
    blueprint = current_blueprint_record(records, phase)
    if blueprint is None:
        return {}
    body = blueprint.get("body") or ""
    plan = body_sections(body).get("Implementation Plan", "")
    local = body_subsections(plan).get("Local decisions", "")
    found: dict[str, str] = {}
    for raw in local.splitlines():
        match = _KEEP.fullmatch(raw.strip())
        if match is not None:
            found.setdefault(match.group(1), match.group(2).strip())
    return found


def _effective_files(phase: Phase, records: Sequence[Record]) -> tuple[str, ...]:
    blueprint = current_blueprint_record(records, phase.subject)
    if blueprint is not None:
        body = blueprint.get("body") or ""
        plan = body_sections(body).get("Implementation Plan", "")
        parsed, _ = parse_touchpoints(body_subsections(plan).get("Touchpoints", ""))
        return tuple(path for _, _, path in parsed)
    shape = parse_shape(phase.body, phase.subject)
    if shape.present and not shape.problems:
        return shape.files
    return ()


def _normalized(pattern: str) -> str:
    return f"{pattern}**" if pattern.endswith("/") else pattern


def _valid_patterns(files: Sequence[str]) -> list[str]:
    patterns: list[str] = []
    for value in files:
        normalized = _normalized(value)
        if invalid_pattern(normalized) is None:
            patterns.append(normalized)
    return patterns


def _share_witness(left: Sequence[str], right: Sequence[str]) -> str | None:
    for first in _valid_patterns(left):
        for second in _valid_patterns(right):
            found = overlap(pattern_for(first), pattern_for(second))
            if found is not None:
                return found
    return None


def shared_files(left: Phase, right: Phase, records: Sequence[Record]) -> str | None:
    """Return one shared file witness for two phases, or None when they do not overlap."""
    return _share_witness(_effective_files(left, records), _effective_files(right, records))


def _required_map(records: Sequence[Record]) -> dict[str, tuple[str, ...]]:
    from orchestra.score.planning.phase_contract import required_phase_slugs

    return {slug: required_phase_slugs(phase) for slug, phase in _phases(records).items()}


def _reaches(start: str, goal: str, required: dict[str, tuple[str, ...]]) -> bool:
    seen: set[str] = set()
    pending: deque[str] = deque([start])
    while pending:
        current = pending.pop()
        for name in required.get(current, ()):
            if name == goal:
                return True
            if name not in seen:
                seen.add(name)
                pending.append(name)
    return False


def _pair_warnings(
    records: Sequence[Record],
    target: Phase,
    shape: Shape,
    reasons: dict[str, str],
) -> list[ShapeWarning]:
    phases = {
        slug: phase
        for slug, phase in _phases(records).items()
        if phase.milestone == target.milestone
        and phase.record["lifecycle_state"] in OPEN_STAGED_STATES
    }
    ordered = sorted(phases.values(), key=lambda phase: (phase.ordinal, phase.subject))
    positions = {phase.subject: index for index, phase in enumerate(ordered)}
    target_files = _effective_files(target, records)
    target_size = shape.size if shape.present and not shape.problems else None
    required = _required_map(records)
    warnings: list[ShapeWarning] = []
    for other in sorted(phases.values(), key=lambda phase: phase.subject):
        if other.subject == target.subject:
            continue
        witness = _share_witness(target_files, _effective_files(other, records))
        if witness is None:
            continue
        other_shape = parse_shape(other.body, other.subject)
        other_size = other_shape.size if other_shape.present and not other_shape.problems else None
        neighbours = abs(positions.get(target.subject, -1) - positions.get(other.subject, -1)) == 1
        if (
            neighbours
            and target_size is not None
            and other_size is not None
            and target_size < SIZE_MIN
            and other_size < SIZE_MIN
        ):
            warning_id = f"small-phases {other.subject}"
            warnings.append(
                ShapeWarning(
                    warning_id,
                    f"phase {target.subject} and neighbour {other.subject} are both below "
                    f"{SIZE_MIN} lines and share {witness}",
                    reasons.get(warning_id),
                )
            )
            continue
        if _reaches(target.subject, other.subject, required) or _reaches(
            other.subject, target.subject, required
        ):
            continue
        warning_id = f"files-shared {other.subject}"
        warnings.append(
            ShapeWarning(
                warning_id,
                f"phase {target.subject} and independent phase {other.subject} share {witness}",
                reasons.get(warning_id),
            )
        )
    return warnings
