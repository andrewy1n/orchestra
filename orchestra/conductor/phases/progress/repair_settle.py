"""Settle the repairs of a merged phase.

`close` and `verify ingest` both call this module and either may run first. A repair becomes
`fixed` once its phase merged with a valid proof or sign-off, and, for a repair that a check
opened, once that check passed on a commit on the default branch that contains the merge commit.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.check_run import read_check_runs
from orchestra.canon.project import Project
from orchestra.canon.project_config import AREA_TRIGGERS
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.landing.landing import is_milestone_branch, latest_pull_request
from orchestra.conductor.phases.progress.repair_state import (
    descent_covers,
    linked_phase,
)
from orchestra.conductor.verification.evidence.revision import revision_matches
from orchestra.conductor.verification.repair_proof import (
    PROOF_METHOD,
    Covers,
    proof_runs,
    proof_status,
    sign_off_status,
    sign_offs,
)
from orchestra.score.lookups import corrected_ids
from orchestra.score.planning.phase import (
    DEFAULT_LANDING_BASE,
    Phase,
    current_phase_model,
    landing_base_ref,
)
from orchestra.score.planning.repair import REPAIR_TYPE, Repair, linked_repairs, read_repair
from orchestra.tools import Git

CHECK_SOURCE = "check:"


@dataclass(frozen=True)
class Settlement:
    repair: str
    fixed: bool
    reason: str

    def line(self) -> str:
        return f"repair {self.repair}: " + ("fixed" if self.fixed else f"left open, {self.reason}")


def _proof_problem(records: Sequence[Record], repair: Repair, phase: Phase, covers: Covers) -> str:
    if repair.proof == PROOF_METHOD:
        status = proof_status(repair, proof_runs(records, phase.subject, repair.subject), covers)
    else:
        status = sign_off_status(repair, sign_offs(records, phase.subject, repair.subject), covers)
    return "" if status.holds else status.detail


def _branch_tip(git: Git, branch: str) -> str | None:
    return git.resolve(f"refs/remotes/origin/{branch}") or git.resolve(f"refs/heads/{branch}")


def _default_branch(git: Git, phase: Phase) -> tuple[str, str | None]:
    """Name and tip of the default branch: origin/HEAD, else the phase's non-milestone base."""
    remote_head = "refs/remotes/origin/HEAD"
    target = git.symbolic_target(remote_head)
    tip = git.resolve(remote_head)
    if target is not None or tip is not None:
        return (target or "origin/HEAD").removeprefix("origin/"), tip
    base = landing_base_ref(phase)
    branch = DEFAULT_LANDING_BASE if is_milestone_branch(base) else base
    return branch, _branch_tip(git, branch)


def _history(git: Git, *args: str) -> list[tuple[str, str]]:
    """Commits and their trees, oldest first."""
    lines = git.text("log", "--reverse", "--format=%H %T", *args).splitlines()
    return [(commit, tree) for commit, tree in (line.split() for line in lines)]


def _milestone_landing(git: Git, phase: Phase, merge_commit: str, tip: str) -> str | None:
    """The default-branch commit that brought in the milestone content by squash or rebase."""
    milestone = landing_base_ref(phase)
    merged = git.resolve(merge_commit)
    if not is_milestone_branch(milestone) or merged is None:
        return None
    fork = git.try_merge_base(merged, tip)
    if fork is None:
        return None
    touched = set(git.changed_paths(fork, merged))
    if not touched:
        return None
    sources = [(merged, git.tree_of(merged))]
    head = _branch_tip(git, milestone)
    if head is not None and git.is_ancestor(merged, head):
        sources += _history(git, "--ancestry-path", f"{merged}..{head}")
    landings = _history(git, "--first-parent", f"{fork}..{tip}")
    trees = {tree for _, tree in sources}
    for landing, tree in landings:
        if tree in trees:
            return landing
    changes: dict[str, set[str]] = {}
    for source, _ in reversed(sources):
        changes[source] = set(git.changed_paths(git.merge_base(source, tip), source))
    for landing, _ in landings:
        parent = git.resolve(f"{landing}^")
        if parent is None or touched.isdisjoint(git.changed_paths(parent, landing)):
            continue
        for source, paths in changes.items():
            if paths and paths.isdisjoint(git.changed_paths(source, landing)):
                return landing
    return None


def _check_problem(
    records: Sequence[Record], repair: Repair, phase: Phase, git: Git, merge_commit: str
) -> str:
    if not repair.source.startswith(CHECK_SOURCE):
        return ""
    check = repair.source.removeprefix(CHECK_SOURCE)
    branch, tip = _default_branch(git, phase)
    corrected = corrected_ids(records, snapshot=False)
    landed: list[str | None] = []
    for run in read_check_runs(records):
        if (
            run.id in corrected
            or run.check != check
            or run.result != "pass"
            or run.trigger not in AREA_TRIGGERS
            or tip is None
        ):
            continue
        revision = git.resolve(run.revision)
        if revision is None or not git.is_ancestor(revision, tip):
            continue
        if git.is_ancestor(merge_commit, revision):
            return ""
        if not landed:
            landed.append(_milestone_landing(git, phase, merge_commit, tip))
        if landed[0] is not None and git.is_ancestor(landed[0], revision):
            return ""
    return f"waiting for check {check} to pass on {branch} at a commit that contains {merge_commit}"


def _settle(
    project: Project,
    records: Sequence[Record],
    repair: Repair,
    phase: Phase,
    repo: Path,
    head: str,
    merge_commit: str,
) -> Settlement:
    def exact(revision: str) -> bool:
        return revision_matches(revision, head)

    covers = exact if repair.proof == PROOF_METHOD else descent_covers(repo)(phase, head)
    reason = _proof_problem(records, repair, phase, covers) or _check_problem(
        records, repair, phase, Git(repo), merge_commit
    )
    changes: JsonObject = {
        **({"merge_commit": merge_commit} if repair.merge_commit != merge_commit else {}),
        **({} if reason else {"resolution": "fixed"}),
    }
    if changes:
        project.update(repair.record["id"], payload=changes)
    return Settlement(repair.subject, not reason, reason)


def settle_merged_phase(
    project: Project, repo: Path, phase: str, *, merged_head: str, merge_commit: str
) -> tuple[Settlement, ...]:
    """Store the merge commit on each open linked repair and fix those that hold."""
    records = project.records()
    current = current_phase_model(phase, records)
    if current is None:
        raise LookupError(f"phase {phase!r} not found")
    return tuple(
        _settle(project, records, repair, current, repo, merged_head, merge_commit)
        for repair in linked_repairs(current.repairs, records)
        if repair.resolution is None
    )


def settle_check_repairs(project: Project, repo: Path) -> tuple[Settlement, ...]:
    """Fix the repairs that wait for a check on the default branch."""
    records = project.records()
    settled: list[Settlement] = []
    for record in records:
        if record["record_type"] != REPAIR_TYPE or record["lifecycle_state"] != "active":
            continue
        repair = read_repair(record)
        if (
            repair.resolution is not None
            or repair.merge_commit is None
            or not repair.source.startswith(CHECK_SOURCE)
        ):
            continue
        phase = linked_phase(repair, records)
        landing = latest_pull_request(records, phase.subject) if phase is not None else None
        if phase is None or landing is None or landing.head_sha is None:
            continue
        settled.append(
            _settle(project, records, repair, phase, repo, landing.head_sha, repair.merge_commit)
        )
    return tuple(settled)
