"""Four-term phase gate behind `orchestra gate` and the gate step of `orchestra land`.

The gate checks four terms:
1. Initial `score:work-item` records are done (`work-items-done`).
2. Blocking `phase-verify` checks pass at HEAD (`check-at-head:<id>`).
3. Independent reviewer returned PASS at HEAD with no open human findings (`reviewer-pass-at-head`).
4. Changed protected paths match the phase's Blueprint declarations (`protected-paths-match-blueprint`).
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.errors import RecordShapeError
from orchestra.canon.field_values import field_value
from orchestra.canon.project import Project
from orchestra.canon.project_config import CheckSpec, ProjectConfig, load_project_config
from orchestra.canon.types import Record
from orchestra.conductor.landing.landing import LandingPlace, phase_place
from orchestra.conductor.verification.evidence import head_evidence
from orchestra.conductor.verification.evidence.head_evidence import EvidenceIndex
from orchestra.conductor.verification.review import protected_paths
from orchestra.conductor.verification.review.path_match import is_protected, load_patterns
from orchestra.score.lookups import direct_corrected_ids, live_work_items
from orchestra.score.planning.blueprint import current_blueprint
from orchestra.score.planning.phase import Phase, current_phase_model
from orchestra.score.workflow.workflow_blockers import is_open_finding
from orchestra.score.workflow.workflow_reviews import protected_paths_approval
from orchestra.tools import Git
from orchestra.tools.errors import ToolError
from orchestra.tuner.catalog import select_checks
from orchestra.tuner.evidence.quarantine import active_quarantines, utc_today

METADATA_DIR = ".canon/"


@dataclass(frozen=True)
class Term:
    name: str
    holds: bool
    detail: str = ""


def _changed_paths(git: Git, rev_range: str) -> set[str]:
    result = git.run("diff", "--name-only", "--no-renames", "-z", rev_range)
    if result.returncode != 0:
        raise RuntimeError(f"git diff {rev_range} failed: {result.stderr.strip()}")
    return {path for path in result.stdout.split("\0") if path}


def _paths_needing_review(
    git: Git, reviewed: str, head: str, base: str, paths: list[str]
) -> list[str]:
    fork = git.merge_base(head, base)
    if fork == head:
        return paths
    phase_touched = _changed_paths(git, f"{git.merge_base(reviewed, base)}..{reviewed}")
    base_differs = _changed_paths(git, f"{fork}..{head}")
    return [path for path in paths if path in base_differs or path in phase_touched]


def _descent_term(
    worktree: Path, reviewed: str, base: str, git_at: Callable[[Path], Git] = Git
) -> Term:
    name = "head-descends-from-review"
    if not reviewed:
        return Term(name, False, "no review check-run")
    try:
        head = git_at(worktree).head()
    except (OSError, RuntimeError) as exc:
        return Term(name, False, f"cannot resolve the worktree HEAD: {exc}")
    git = git_at(worktree)
    try:
        descends = git.is_ancestor(reviewed, head)
    except ToolError as error:
        detail = error.stderr.strip() or str(error)
        return Term(name, False, f"{' '.join(error.argv)} failed: {detail}")
    if not descends:
        return Term(name, False, f"worktree HEAD {head} does not descend from {reviewed}")
    diff = git.run("diff", "--name-only", "--no-renames", "-z", f"{reviewed}..{head}")
    if diff.returncode != 0:
        return Term(name, False, f"git diff {reviewed}..{head} failed: {diff.stderr.strip()}")
    changed = [path for path in diff.stdout.split("\0") if path]
    other = [path for path in changed if not path.startswith(METADATA_DIR)]
    if other:
        try:
            other = _paths_needing_review(git, reviewed, head, base, other)
        except ToolError as error:
            detail = error.stderr.strip() or str(error)
            return Term(name, False, f"{' '.join(error.argv)} failed: {detail}")
        except RuntimeError as exc:
            return Term(name, False, str(exc))
    if other:
        return Term(
            name,
            False,
            f"paths changed after review outside .canon/ (compared with base {base}): "
            f"{', '.join(other)}",
        )
    return Term(name, True)


def _str(record: Record, key: str) -> str:
    value = field_value(record, key)
    return value if isinstance(value, str) else ""


def _work_items_term(records: Sequence[Record], phase_slug: str) -> Term:
    items = live_work_items(phase_slug, records)
    if not items:
        return Term("work-items-done", False, "no work-items for phase")
    incomplete = sorted(item["subject"] for item in items if item["lifecycle_state"] != "done")
    if incomplete:
        return Term("work-items-done", False, f"work-items not done: {', '.join(incomplete)}")
    return Term("work-items-done", True)


def _check_term(
    index: EvidenceIndex, phase_slug: str, effort: str, check: CheckSpec, head: str
) -> Term:
    name = f"check-at-head:{check.id}"
    if not head:
        return Term(name, False, "no review check-run")
    if check.kind == "review":
        answer = head_evidence.review_at_head(index, phase_slug, effort, head)
        return Term(name, answer.holds, answer.reason)
    answer = head_evidence.check_at_head(index, check.id, f"{phase_slug}-{check.id}", head)
    return Term(name, answer.holds, answer.reason)


def _check_terms(
    index: EvidenceIndex,
    phase: Phase,
    config: ProjectConfig | None,
    head: str,
    quarantined: frozenset[str],
) -> list[Term]:
    if config is None:
        return [Term("check-at-head:catalog", False, "no check catalog configured")]
    selected = select_checks(config, "phase-verify", quarantined)
    if not selected:
        return [Term("check-at-head:catalog", False, "no phase-verify checks configured")]
    return [
        _check_term(index, phase.subject, phase.effort, item.check, head)
        for item in selected
        if item.gate == "block" and item.check.kind != "review"
    ]


def _open_human_findings(records: Sequence[Record], phase_slug: str, effort: str) -> list[str]:
    corrected = direct_corrected_ids(records)
    names: list[str] = []
    for record in records:
        if record["id"] in corrected or not is_open_finding(record):
            continue
        finding_phase = _str(record, "phase")
        finding_effort = _str(record, "effort")
        if finding_phase == phase_slug or (not finding_phase and finding_effort == effort):
            names.append(record["subject"])
    return sorted(names)


def _reviewer_term(
    records: Sequence[Record],
    index: EvidenceIndex,
    phase: Phase,
    effective_head: str,
    descent_detail: str,
) -> Term:
    name = "reviewer-pass-at-head"
    if descent_detail:
        return Term(name, False, descent_detail)
    if not effective_head:
        return Term(name, False, "no review check-run")
    answer = head_evidence.review_at_head(index, phase.subject, phase.effort, effective_head)
    if not answer.holds:
        return Term(name, False, answer.reason)
    findings = _open_human_findings(records, phase.subject, phase.effort)
    if findings:
        return Term(name, False, f"open human findings: {', '.join(findings)}")
    return Term(name, True)


def _protected_paths_term(
    records: Sequence[Record],
    phase: Phase,
    place: LandingPlace,
    worktree: Path | None,
    git_at: Callable[[Path], Git],
) -> Term:
    name = "protected-paths-match-blueprint"
    if worktree is None:
        return Term(name, False, "no phase worktree to diff")
    git = git_at(worktree)
    if git.resolve(place.base) is None:
        if (worktree / protected_paths.PROTECTED_PATHS_FILE).exists() or git.show_bytes(
            "HEAD", protected_paths.PROTECTED_PATHS_FILE
        ) is not None:
            return Term(
                name, False, f"cannot resolve base {place.base!r} to verify protected paths"
            )
        return Term(name, True)
    raw_patterns = git.show_bytes(place.base, protected_paths.PROTECTED_PATHS_FILE)
    if raw_patterns is None:
        return Term(name, True)
    patterns = load_patterns(raw_patterns.decode())
    if not patterns:
        return Term(name, True)
    diff = git.run("diff", "--name-only", "--no-renames", "-z", f"{place.base}..HEAD")
    if diff.returncode != 0:
        return Term(
            name, False, f"cannot list changed paths {place.base}..HEAD: {diff.stderr.strip()}"
        )
    changed = [
        path
        for path in diff.stdout.split("\0")
        if path and (path == protected_paths.PROTECTED_PATHS_FILE or is_protected(path, patterns))
    ]
    if not changed:
        return Term(name, True)
    try:
        blueprint = current_blueprint(records, phase.subject)
    except RecordShapeError as exc:
        return Term(name, False, str(exc))
    if blueprint is not None:
        narrow = list(blueprint.protected_paths)
        approved = True
    else:
        # Legacy compatibility for pre-Blueprint phases; remove once all phases carry a score:blueprint.
        narrow = protected_paths.effective_declared_paths(phase.body)
        approved = protected_paths_approval(records, phase.subject).state == "current"
    undeclared = [
        path
        for path in changed
        if path in protected_paths.ALWAYS_HUMAN_PATHS
        or not approved
        or not is_protected(path, narrow)
    ]
    if undeclared:
        return Term(name, False, f"undeclared protected paths: {', '.join(undeclared)}")
    return Term(name, True)


def _gate_quarantines(
    records: list[Record], repo: Path, store: Path, git_at: Callable[[Path], Git]
) -> frozenset[str]:
    quarantined = active_quarantines(records, utc_today(), store)
    if not quarantined:
        return quarantined
    try:
        if git_at(repo).common_dir() == git_at(store).common_dir():
            return quarantined
        reason = f"the Landing repo {repo} is not the store repository {store}"
    except ToolError as error:
        reason = f"cannot compare the Landing repo with the store repository: {error}"
    print(f"warning: no quarantine applied in the phase gate: {reason}", file=sys.stderr)
    return frozenset()


def gate_terms(
    project: Project,
    phase_slug: str,
    *,
    head_worktree: Path | None = None,
) -> list[Term]:
    """Every phase gate term for the phase, held or not.

    Raises LookupError when the store has no such phase.
    """
    store = project.project_root
    records = project.records()
    phase = current_phase_model(phase_slug, records)
    if phase is None:
        raise LookupError(f"phase {phase_slug!r} not found")
    place = phase_place(phase, store)
    config = load_project_config(head_worktree if head_worktree is not None else store)
    return gate_terms_for(
        records, phase, place, store=store, config=config, head_worktree=head_worktree
    )


def gate_terms_for(
    records: list[Record],
    phase: Phase,
    place: LandingPlace,
    *,
    store: Path,
    config: ProjectConfig | None,
    head_worktree: Path | None = None,
    git_at: Callable[[Path], Git] = Git,
) -> list[Term]:
    """Four-term phase gate over an in-memory record snapshot."""
    phase_slug = phase.subject
    effort = phase.effort

    index = EvidenceIndex(records)
    latest_review = head_evidence.latest_review(index, phase_slug, effort)
    reviewed = index.check_run(latest_review).revision if latest_review else ""

    worktree = (
        head_worktree
        if head_worktree is not None
        else (place.worktree if place.worktree.is_dir() else None)
    )
    descent_detail = ""
    effective_head = reviewed
    if worktree is not None:
        descent = _descent_term(worktree, reviewed, place.base, git_at)
        if not descent.holds:
            descent_detail = descent.detail
            effective_head = git_at(worktree).resolve("HEAD") or ""

    quarantined = _gate_quarantines(records, place.repo, store, git_at)
    terms: list[Term] = [
        _work_items_term(records, phase_slug),
        *_check_terms(index, phase, config, effective_head, quarantined),
        _reviewer_term(records, index, phase, effective_head, descent_detail),
        _protected_paths_term(records, phase, place, worktree, git_at),
    ]
    return terms


def missing_terms(terms: Sequence[Term]) -> list[Term]:
    return [term for term in terms if not term.holds]


def format_missing(terms: Sequence[Term]) -> list[str]:
    return [f"missing {t.name}" + (f": {t.detail}" if t.detail else "") for t in terms]
