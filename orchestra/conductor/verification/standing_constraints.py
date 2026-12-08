from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from orchestra.canon.check_run import read_check_run
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.fields import (
    record_optional_text_list,
    record_required_text,
)
from orchestra.canon.types import Record
from orchestra.conductor.verification.evidence import head_evidence
from orchestra.conductor.verification.evidence.head_evidence import EvidenceIndex
from orchestra.conductor.verification.requirements import (
    UNVERIFIED,
    VERIFIED,
    RequirementState,
)
from orchestra.score.lookups import latest_record
from orchestra.score.planning.blueprint import current_blueprint
from orchestra.score.planning.phase import Phase, landing_base_ref
from orchestra.score.planning.standing_constraint import (
    RECORD_TYPE,
    is_current_constraint,
    read_standing_constraint,
)
from orchestra.tools import Git

VIOLATED = "violated"
INCONCLUSIVE = "inconclusive"
Outcome = RequirementState | Literal["violated", "inconclusive"]
_DEAD_STATES = ("superseded", "retracted")
_COMPONENT_TYPE = "composer:component"
_INTERFACE_TYPE = "composer:interface"


@dataclass(frozen=True)
class ConstraintOutcome:
    name: str
    area: str
    pinned_id: str
    outcome: Outcome
    check_run_id: str | None
    evidence: str
    newer_id: str | None


@dataclass(frozen=True)
class ConstraintResult:
    outcome: Outcome
    constraint_id: str
    revision: str


@dataclass(frozen=True)
class TouchedSurfaces:
    components: tuple[str, ...]
    interfaces: tuple[str, ...]
    areas: frozenset[str]


def _run_outcome(holds: bool, run: Record) -> Outcome:
    if holds:
        return VERIFIED
    return VIOLATED if read_check_run(run).result == "fail" else INCONCLUSIVE


def criterion_id(constraint_id: str) -> str:
    return f"standing-constraint:{constraint_id}"


def resolve_phase_changed_paths(
    work: Path, phase: Phase | None
) -> tuple[tuple[str, ...], str | None]:
    """Resolve changed paths in ``base..HEAD`` for the phase landing base, or return an error."""
    base = landing_base_ref(phase)
    git = Git(work)
    head_commit = git.resolve("HEAD")
    if head_commit is None:
        return (), f"HEAD does not resolve in {work}"
    base_commit = git.resolve(base)
    if base_commit is None:
        return (), f"base ref {base!r} does not resolve in {work}"
    merge_base = git.run("merge-base", head_commit, base_commit)
    if merge_base.returncode != 0:
        detail = (merge_base.stderr or merge_base.stdout).strip()
        return (), f"git merge-base {head_commit} {base_commit} failed: {detail}"
    fork = merge_base.stdout.strip()
    diff = git.run("diff", "--name-only", "--no-renames", "-z", f"{fork}..{head_commit}")
    if diff.returncode != 0:
        return (), f"git diff {fork}..{head_commit} failed: {diff.stderr.strip()}"
    return tuple(sorted({path for path in diff.stdout.split("\0") if path})), None


def phase_changed_paths(work: Path, phase: Phase | None) -> tuple[str, ...]:
    """Return changed paths in ``base..HEAD`` for the phase landing base."""
    paths, error = resolve_phase_changed_paths(work, phase)
    if error is not None:
        raise RuntimeError(error)
    return paths


def _current_by_subject(records: Sequence[Record], record_type: str) -> list[Record]:
    grouped: dict[str, list[Record]] = {}
    for record in records:
        if record["record_type"] == record_type and record["lifecycle_state"] not in _DEAD_STATES:
            grouped.setdefault(record["subject"], []).append(record)
    return [
        latest
        for subject in sorted(grouped)
        if (latest := latest_record(grouped[subject])) is not None
    ]


def _normalize_match_text(value: str) -> str:
    normalized = value.replace("\\", "/")
    if normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.strip("/")


def _module_candidates(path: str) -> tuple[str, ...]:
    module_path = path[:-3] if path.endswith(".py") else path
    parts = module_path.split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    candidates = [".".join(parts)]
    if len(parts) > 1 and parts[0] == "src":
        candidates.append(".".join(parts[1:]))
    return tuple(candidates)


def _prefix_matches(path: str, prefix: str) -> bool:
    norm_path = _normalize_match_text(path)
    norm_prefix = _normalize_match_text(prefix)
    if not norm_path or not norm_prefix:
        return False
    if norm_path == norm_prefix or norm_path.startswith(f"{norm_prefix}/"):
        return True
    if "/" in norm_prefix:
        return False
    return any(
        candidate == norm_prefix or candidate.startswith(f"{norm_prefix}.")
        for candidate in _module_candidates(norm_path)
    )


def touched_surfaces(records: Sequence[Record], changed_paths: Sequence[str]) -> TouchedSurfaces:
    if not changed_paths:
        return TouchedSurfaces((), (), frozenset())
    components: list[tuple[str, str, tuple[str, ...]]] = [
        (
            record["subject"],
            record_required_text(record, "area"),
            record_optional_text_list(record, "module_prefixes"),
        )
        for record in _current_by_subject(records, _COMPONENT_TYPE)
    ]
    interfaces: list[tuple[str, tuple[str, ...]]] = [
        (
            record["subject"],
            record_optional_text_list(record, "connects"),
        )
        for record in _current_by_subject(records, _INTERFACE_TYPE)
    ]
    hit_components = sorted(
        {
            name
            for name, _area, prefixes in components
            if any(_prefix_matches(path, prefix) for path in changed_paths for prefix in prefixes)
        }
    )
    hit_set = set(hit_components)
    hit_interfaces = sorted(
        {name for name, connects in interfaces if any(target in hit_set for target in connects)}
    )
    hit_areas = frozenset(area for name, area, _prefixes in components if name in hit_set and area)
    return TouchedSurfaces(tuple(hit_components), tuple(hit_interfaces), hit_areas)


def _matching_area_or_target_ids(
    records: Sequence[Record], changed_paths: Sequence[str]
) -> list[str]:
    surfaces = touched_surfaces(records, changed_paths)
    if not surfaces.components and not surfaces.interfaces and not surfaces.areas:
        return []
    targets_hit = set(surfaces.components) | set(surfaces.interfaces)
    matched: list[str] = []
    for record in _current_by_subject(records, RECORD_TYPE):
        if not is_current_constraint(record):
            continue
        parsed = read_standing_constraint(record)
        targets = record_optional_text_list(record, "targets")
        if parsed.area in surfaces.areas or any(target in targets_hit for target in targets):
            matched.append(record["id"])
    return matched


def pinned_constraint_ids(
    records: Sequence[Record],
    phase: str,
    *,
    changed_paths: Sequence[str] = (),
) -> list[str]:
    blueprint = current_blueprint(records, phase)
    ids: list[str] = []
    if blueprint is not None:
        ids.extend(blueprint.standing_constraints)
    if changed_paths:
        ids.extend(_matching_area_or_target_ids(records, changed_paths))
    return list(dict.fromkeys(ids))


def pinned_constraints(
    records: Sequence[Record],
    phase: str,
    *,
    changed_paths: Sequence[str] = (),
) -> list[Record]:
    ids = pinned_constraint_ids(records, phase, changed_paths=changed_paths)
    if not ids:
        return []
    by_id = {record["id"]: record for record in records}
    constraints: list[Record] = []
    for pinned_id in ids:
        pinned = by_id.get(pinned_id)
        if pinned is None or pinned["record_type"] != RECORD_TYPE:
            raise RecordShapeError(
                pinned_id, "standing_constraints", "pin does not resolve to a standing constraint"
            )
        constraints.append(pinned)
    return constraints


def _newer_id(records: Sequence[Record], pinned: Record) -> str | None:
    for record in records:
        if (
            record["record_type"] == RECORD_TYPE
            and record["lifecycle_state"] == "active"
            and record["subject"] == pinned["subject"]
            and record["id"] != pinned["id"]
        ):
            return record["id"]
    return None


def _evidence(run: Record) -> str:
    body = run.get("body")
    return body if isinstance(body, str) else ""


def standing_constraint_status(
    records: Sequence[Record],
    phase: str,
    head: str | None,
    *,
    changed_paths: Sequence[str] = (),
) -> list[ConstraintOutcome]:
    index = EvidenceIndex(records)
    outcomes: list[ConstraintOutcome] = []
    for pinned in pinned_constraints(records, phase, changed_paths=changed_paths):
        pinned_id = pinned["id"]
        run: Record | None = None
        reason = "no revision to check against"
        outcome: Outcome = UNVERIFIED
        if head is not None:
            answer = head_evidence.criterion_runner_at_head(index, criterion_id(pinned_id), head)
            run, reason = answer.run, answer.reason
            if run is not None:
                outcome = VERIFIED if answer.holds else "violated"
        outcomes.append(
            ConstraintOutcome(
                name=pinned["subject"],
                area=str(pinned["payload"].get("area", "")),
                pinned_id=pinned_id,
                outcome=outcome,
                check_run_id=run["id"] if run is not None else None,
                evidence=_evidence(run) if run is not None else reason,
                newer_id=_newer_id(records, pinned),
            )
        )
    return outcomes


def constraint_outcomes(
    records: Sequence[Record], constraint_ids: Sequence[str], revision: str
) -> list[ConstraintResult]:
    index = EvidenceIndex(records)
    results: list[ConstraintResult] = []
    for constraint_id in constraint_ids:
        answer = head_evidence.criterion_runner_at_head(
            index, criterion_id(constraint_id), revision
        )
        outcome: Outcome = UNVERIFIED
        if answer.run is not None:
            outcome = _run_outcome(answer.holds, answer.run)
        results.append(ConstraintResult(outcome, constraint_id, revision))
    return results
