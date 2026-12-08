"""Plan-driven phase gate behind `orchestra gate` and the gate step of `orchestra land`.

Evaluates initial work-items completion plus every blocking obligation derived by
`resolve_verification_plan(..., scope="phase")` at worktree HEAD (catalog checks,
standing constraints, unmet requirements, and blocking reviewer pass with descent and
open human finding checks). Surface and advisory obligations never block the gate.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.field_values import field_value
from orchestra.canon.project import Project
from orchestra.canon.project_config import ProjectConfig, load_project_config
from orchestra.canon.types import Record
from orchestra.conductor.landing.landing import LandingPlace, phase_place
from orchestra.conductor.verification.evidence import head_evidence
from orchestra.conductor.verification.evidence.head_evidence import EvidenceIndex
from orchestra.conductor.verification.plan import VerificationPlan, resolve_verification_plan
from orchestra.conductor.verification.review.trust_surface import trust_surface_patterns
from orchestra.score.lookups import direct_corrected_ids, live_work_items
from orchestra.score.planning.blueprint import current_blueprint
from orchestra.score.planning.effort import current_effort
from orchestra.score.planning.phase import Phase, current_phase_model
from orchestra.score.workflow.workflow_blockers import is_open_finding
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


def _diff_context(
    work: Path, base: str, head: str, git_at: Callable[[Path], Git]
) -> tuple[tuple[str, ...], tuple[str, ...] | None]:
    if not head:
        return (), None
    git = git_at(work)
    head_commit = git.resolve(head)
    base_commit = git.resolve(base)
    if head_commit is None or base_commit is None:
        return (), None
    fork = git.try_merge_base(head_commit, base_commit) or base_commit
    diff = git.run("diff", "--name-only", "--no-renames", "-z", f"{fork}..{head_commit}")
    if diff.returncode != 0:
        return (), None
    changed = tuple(sorted({path for path in diff.stdout.split("\0") if path}))
    return changed, trust_surface_patterns(work, fork)


def _plan_terms(
    plan: VerificationPlan,
    config: ProjectConfig,
    quarantined: frozenset[str],
    *,
    has_review_check: bool,
) -> list[Term]:
    selected = select_checks(config, "phase-verify", quarantined)
    if not selected:
        terms = [Term("check-at-head:catalog", False, "no phase-verify checks configured")]
        for ob in plan.blocking:
            if ob.source == "standing-constraint":
                terms.append(
                    Term(ob.id, ob.status == "passed", "" if ob.status == "passed" else ob.detail)
                )
        return terms
    terms: list[Term] = []
    for ob in plan.blocking:
        if ob.id == "check:review" and has_review_check:
            continue
        if ob.source == "catalog":
            check_id = ob.verifiers[0] if ob.verifiers else ob.id.removeprefix("check:")
            terms.append(
                Term(
                    f"check-at-head:{check_id}",
                    ob.status == "passed",
                    "" if ob.status == "passed" else ob.detail,
                )
            )
        elif ob.source == "standing-constraint":
            terms.append(
                Term(ob.id, ob.status == "passed", "" if ob.status == "passed" else ob.detail)
            )
        elif ob.source == "blueprint" and ob.status != "passed":
            terms.append(Term(ob.id, False, ob.detail))
    return terms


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
    """Plan-driven phase gate over an in-memory record snapshot."""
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
    terms: list[Term] = [_work_items_term(records, phase_slug)]
    if config is None:
        terms.append(Term("check-at-head:catalog", False, "no check catalog configured"))
    else:
        git_root = (
            worktree
            if worktree is not None
            else (place.repo if (place.repo / ".git").exists() else None)
        )
        changed_paths, base_trust_paths = (
            _diff_context(git_root, place.base, effective_head, git_at)
            if git_root is not None and effective_head
            else ((), None)
        )
        effort_model = current_effort(records, effort)
        resolved_kind = effort_model.kind if effort_model is not None else "deliver"
        plan = resolve_verification_plan(
            config=config,
            records=records,
            phase=phase,
            blueprint=current_blueprint(records, phase_slug),
            changed_paths=changed_paths,
            head=effective_head,
            base=place.base,
            scope="phase",
            kind=resolved_kind,
            base_trust_paths=base_trust_paths,
            quarantined=quarantined,
        )
        terms.extend(
            _plan_terms(
                plan,
                config,
                quarantined,
                has_review_check=True,
            )
        )
    terms.append(_reviewer_term(records, index, phase, effective_head, descent_detail))
    return terms


def missing_terms(terms: Sequence[Term]) -> list[Term]:
    return [term for term in terms if not term.holds]


def format_missing(terms: Sequence[Term]) -> list[str]:
    return [f"missing {t.name}" + (f": {t.detail}" if t.detail else "") for t in terms]
