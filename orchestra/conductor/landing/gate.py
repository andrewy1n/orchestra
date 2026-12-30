"""Plan-driven phase gate behind `orchestra gate` and the gate step of `orchestra land`.

Evaluates initial work-items completion plus every blocking obligation derived by
`resolve_verification_plan(..., scope="phase")` at worktree HEAD (catalog checks,
standing constraints, unmet requirements, and blocking reviewer pass with descent and
open human finding checks). Surface and advisory obligations never block the gate.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.field_values import field_value
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.landing.landing import LandingPlace, phase_place
from orchestra.conductor.landing.work_commit import is_unversioned_store_path
from orchestra.conductor.verification.evidence import head_evidence
from orchestra.conductor.verification.evidence.head_evidence import EvidenceIndex
from orchestra.conductor.verification.evidence.revision import revision_matches
from orchestra.conductor.verification.phase_diff import Unavailable
from orchestra.conductor.verification.phase_plan import load_phase_plan, phase_quarantines
from orchestra.conductor.verification.plan import Obligation
from orchestra.conductor.verification.repair_proof import (
    PROOF_TERM,
    SIGN_OFF_TERM,
    Covers,
    proof_runs,
    proof_status,
    regression_repairs,
    sign_off_repairs,
    sign_off_status,
    sign_offs,
)
from orchestra.config.project_config import ProjectConfig, load_project_config
from orchestra.score.lookups import corrected_ids, live_work_items
from orchestra.score.planning.phase import Phase, current_phase_model
from orchestra.score.planning.repair import linked_repairs
from orchestra.score.workflow.workflow_blockers import is_open_finding
from orchestra.tools import Git
from orchestra.tools.errors import OrchestraError, ToolError
from orchestra.tuner.catalog import select_checks


class DescentReadError(OrchestraError, ValueError):
    """A gate descent git read failed."""


@dataclass(frozen=True)
class Term:
    name: str
    holds: bool
    detail: str = ""


def _descent_tool_error(error: ToolError) -> DescentReadError:
    detail = error.stderr.strip() or str(error)
    command = " ".join(error.argv) if error.argv else Git.executable
    return DescentReadError(f"{command} failed: {detail}")


def _changed_paths(git: Git, rev_range: str) -> set[str]:
    result = git.run("diff", "--name-only", "--no-renames", "-z", rev_range)
    if result.returncode != 0:
        raise DescentReadError(f"git diff {rev_range} failed: {result.stderr.strip()}")
    return {path for path in result.stdout.split("\0") if path}


def _paths_needing_review(
    git: Git, reviewed: str, head: str, base: str, paths: list[str]
) -> list[str]:
    try:
        fork = git.merge_base(head, base)
        if fork == head:
            return paths
        phase_touched = _changed_paths(git, f"{git.merge_base(reviewed, base)}..{reviewed}")
        base_differs = _changed_paths(git, f"{fork}..{head}")
    except ToolError as error:
        raise _descent_tool_error(error) from error
    return [path for path in paths if path in base_differs or path in phase_touched]


def _descent_term(
    worktree: Path,
    reviewed: str,
    base: str,
    git_at: Callable[[Path], Git] = Git,
    head: str | None = None,
) -> Term:
    name = "head-descends-from-review"
    if not reviewed:
        return Term(name, False, "no review check-run")
    git = git_at(worktree)
    try:
        head = head or git.head()
    except ToolError as error:
        raise _descent_tool_error(error) from error
    except OSError as error:
        raise DescentReadError(f"git rev-parse HEAD failed: {error}") from error
    try:
        descends = git.is_ancestor(reviewed, head)
    except ToolError as error:
        raise _descent_tool_error(error) from error
    if not descends:
        return Term(name, False, f"worktree HEAD {head} does not descend from {reviewed}")
    diff = git.run("diff", "--name-only", "--no-renames", "-z", f"{reviewed}..{head}")
    if diff.returncode != 0:
        raise DescentReadError(f"git diff {reviewed}..{head} failed: {diff.stderr.strip()}")
    changed = [path for path in diff.stdout.split("\0") if path]
    other = [path for path in changed if not is_unversioned_store_path(path)]
    if other:
        other = _paths_needing_review(git, reviewed, head, base, other)
    if other:
        return Term(
            name,
            False,
            f"paths changed after review (compared with base {base}): {', '.join(other)}",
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


def _plan_term(ob: Obligation) -> Term:
    name = f"check-at-head:{ob.verifiers[0]}" if ob.source == "catalog" else ob.id
    return Term(name, ob.status == "passed", "" if ob.status == "passed" else ob.detail)


def _plan_terms(
    records: Sequence[Record],
    phase: Phase,
    place: LandingPlace,
    *,
    repo: Path,
    head: str,
    config: ProjectConfig,
    quarantined: frozenset[str],
    git_at: Callable[[Path], Git],
) -> list[Term]:
    selected = select_checks(config, "phase-verify", quarantined)
    terms: list[Term] = []
    if not selected:
        terms.append(Term("check-at-head:catalog", False, "no phase-verify checks configured"))
    if not head:
        return terms + [
            Term(f"check-at-head:{item.check.id}", False, "no review check-run")
            for item in selected
            if item.gate == "block" and item.check.kind != "review"
        ]
    plan = load_phase_plan(
        records,
        phase,
        repo=repo,
        base=place.base,
        head=head,
        config=config,
        quarantined=quarantined,
        trust_surface=False,
        git_at=git_at,
    )
    if isinstance(plan, Unavailable):
        return [*terms, Term("plan-block-obligations-at-head", False, plan.reason)]
    return terms + [
        _plan_term(ob)
        for ob in plan.blocking
        if not (ob.source == "catalog" and config.checks[ob.verifiers[0]].kind == "review")
        and (ob.source != "blueprint" or (bool(selected) and ob.status != "passed"))
    ]


def _open_human_findings(records: Sequence[Record], phase_slug: str, effort: str) -> list[str]:
    corrected = corrected_ids(records, snapshot=False)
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


def evidence_head(
    index: EvidenceIndex,
    phase: Phase,
    worktree: Path | None,
    base: str,
    git_at: Callable[[Path], Git] = Git,
) -> tuple[str, str]:
    """The revision the gate reads evidence at, and why the review does not cover HEAD."""
    review = head_evidence.latest_review(index, phase.subject, phase.effort)
    reviewed = index.check_run(review).revision if review else ""
    if worktree is None:
        return reviewed, ""
    descent = _descent_term(worktree, reviewed, base, git_at)
    if descent.holds:
        return reviewed, ""
    return git_at(worktree).resolve("HEAD") or "", descent.detail


def gate_terms(
    project: Project,
    phase_slug: str,
    *,
    head_worktree: Path | None = None,
    base: str | None = None,
) -> list[Term]:
    """Every phase gate term for the phase, held or not.

    Raises LookupError when the store has no such phase.
    """
    store = project.project_root
    records = project.records()
    phase = current_phase_model(phase_slug, records)
    if phase is None:
        raise LookupError(f"phase {phase_slug!r} not found")
    place = phase_place(phase, store, base=base)
    config = load_project_config(head_worktree if head_worktree is not None else store)
    return gate_terms_for(
        records, phase, place, store=store, config=config, head_worktree=head_worktree
    )


def gate_terms_for(
    records: Sequence[Record],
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

    worktree = (
        head_worktree
        if head_worktree is not None
        else (place.worktree if place.worktree.is_dir() else None)
    )
    index = EvidenceIndex(records)
    effective_head, descent_detail = evidence_head(index, phase, worktree, place.base, git_at)

    terms: list[Term] = [_work_items_term(records, phase_slug)]
    if config is None:
        terms.append(Term("check-at-head:catalog", False, "no check catalog configured"))
    else:
        terms.extend(
            _plan_terms(
                records,
                phase,
                place,
                repo=worktree if worktree is not None else place.repo,
                head=effective_head,
                config=config,
                quarantined=phase_quarantines(records, place.repo, store, git_at),
                git_at=git_at,
            )
        )
    terms.append(_reviewer_term(records, index, phase, effective_head, descent_detail))
    terms.extend(repair_proof_terms(records, phase, effective_head))
    return terms


def repair_proof_terms(records: Sequence[Record], phase: Phase, head: str) -> list[Term]:
    """One term for each open linked repair that a regression test proves.

    A linked repair or proof that cannot be read raises an error that names the record.
    """
    if not phase.repairs:
        return []
    repairs = regression_repairs(linked_repairs(phase.repairs, records))
    proofs = proof_runs(records, phase.subject)
    terms: list[Term] = []
    for repair in repairs:
        if repair.resolution is not None:
            continue
        name = f"{PROOF_TERM}:{repair.subject}"
        if not head:
            terms.append(Term(name, False, "no review check-run"))
            continue
        status = proof_status(repair, proofs, lambda revision: revision_matches(revision, head))
        terms.append(Term(name, status.holds, status.detail))
    return terms


def sign_off_covers(place: LandingPlace, head: str, git_at: Callable[[Path], Git] = Git) -> Covers:
    """Whether a revision covers `head`: the same, or only base changes came after it.

    This is the rule of the review. It reads `place.repo`, so a removed worktree changes nothing.
    """
    git = git_at(place.repo)

    def covers(revision: str) -> bool:
        if revision_matches(revision, head):
            return True
        resolved = git.resolve(revision)
        return (
            resolved is not None
            and _descent_term(place.repo, resolved, place.base, git_at, head).holds
        )

    return covers


def sign_off_terms(
    records: Sequence[Record],
    phase: Phase,
    covers: Covers,
) -> list[Term]:
    """One merge term for each open linked repair that another proof method covers."""
    if not phase.repairs:
        return []
    repairs = sign_off_repairs(linked_repairs(phase.repairs, records))
    terms: list[Term] = []
    for repair in repairs:
        if repair.resolution is not None:
            continue
        status = sign_off_status(repair, sign_offs(records, phase.subject, repair.subject), covers)
        terms.append(Term(f"{SIGN_OFF_TERM}:{repair.subject}", status.holds, status.detail))
    return terms


def merge_sign_off_terms(
    project: Project,
    phase_slug: str,
    head: str,
    *,
    base: str | None = None,
) -> list[Term]:
    """The sign-off terms that block a merge, but not the Ready pull request.

    Raises LookupError when the store has no such phase.
    """
    records = project.records()
    phase = current_phase_model(phase_slug, records)
    if phase is None:
        raise LookupError(f"phase {phase_slug!r} not found")
    place = phase_place(phase, project.project_root, base=base)
    return sign_off_terms(records, phase, sign_off_covers(place, head))


def missing_terms(terms: Sequence[Term]) -> list[Term]:
    return [term for term in terms if not term.holds]


def format_missing(terms: Sequence[Term]) -> list[str]:
    return [f"missing {t.name}" + (f": {t.detail}" if t.detail else "") for t in terms]
