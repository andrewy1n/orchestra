"""Settle the repairs of a merged phase.

`close` and `verify ingest` both call this module and either may run first. A repair becomes
`fixed` once its phase merged with a valid proof or sign-off, and, for a repair that a check
opened, once that check passed on a commit on the default branch that contains the merge commit.
"""

from __future__ import annotations

import re
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.check_run import read_check_runs
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.landing.landing import (
    LANDING,
    is_milestone_branch,
    keep_milestone_tip,
    kept_milestone_ref,
    latest_pull_request,
    read_landing,
)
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
from orchestra.config.project_config import AREA_TRIGGERS
from orchestra.score.lookups import corrected_ids
from orchestra.score.planning.phase import (
    DEFAULT_LANDING_BASE,
    Phase,
    current_phase_model,
    landing_base_ref,
)
from orchestra.score.planning.repair import REPAIR_TYPE, Repair, linked_repairs, read_repair
from orchestra.tools import Git
from orchestra.tools.version import Version

CHECK_SOURCE = "check:"
_MERGE_TREE = Version(2, 38)
_COMMIT = re.compile(r"[0-9a-f]{7,64}")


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


def _entries(git: Git, revision: str, paths: Sequence[str]) -> dict[str, str]:
    listing = git.text(
        "ls-tree", "--full-tree", "-z", revision, "--", *(f":(literal){path}" for path in paths)
    )
    entries: dict[str, str] = {}
    for entry in listing.split("\0"):
        if entry:
            meta, _, path = entry.partition("\t")
            entries[path] = meta
    return entries


def _merged_file_holds(git: Git, into: str, fork: str, source: str) -> bool:
    blobs = git.read_blobs([into, fork, source])
    with tempfile.TemporaryDirectory(prefix="orchestra-merge-") as scratch:
        files = [Path(scratch) / name for name in ("into", "fork", "source")]
        for file, oid in zip(files, (into, fork, source), strict=True):
            file.write_bytes(blobs[oid])
        result = git.run("merge-file", "--quiet", *map(str, files))
        return result.returncode == 0 and files[0].read_bytes() == blobs[into]


def _holds(git: Git, into: str, tree: str, source: str) -> bool:
    """Whether merging `source` into `into` would leave `into` unchanged."""
    fork = git.merge_base(into, source)
    paths = git.changed_paths(fork, source)
    if not paths:
        return False
    if git.version >= _MERGE_TREE:
        args = ("merge-tree", "--write-tree", into, source)
        result = git.run(*args)
        if result.returncode == 1:
            return False
        merged = result.stdout.split()[0] if result.returncode == 0 else git.text(*args)
        return merged == tree
    ours, base, theirs = (_entries(git, rev, paths) for rev in (into, fork, source))
    for path in paths:
        if ours.get(path) == theirs.get(path):
            continue
        sides = [side.get(path, "").split() for side in (ours, base, theirs)]
        if any(len(side) != 3 or side[1] != "blob" for side in sides):
            return False
        into_id, fork_id, source_id = (side[2] for side in sides)
        if not _merged_file_holds(git, into_id, fork_id, source_id):
            return False
    return True


def _recorded_commits(git: Git, records: Sequence[Record]) -> list[str]:
    named = {run.revision for run in read_check_runs(records)}
    named |= {
        head
        for record in records
        if record["record_type"] == LANDING and (head := read_landing(record).head_sha)
    }
    wanted = sorted(name for name in named if _COMMIT.fullmatch(name))
    if not wanted:
        return []
    found = git.text(
        "cat-file",
        "--batch-check=%(objectname) %(objecttype)",
        input="\n".join(wanted),
    )
    return [line.split()[0] for line in found.splitlines() if line.endswith(" commit")]


def _descendants(git: Git, records: Sequence[Record], milestone: str, merged: str) -> list[str]:
    """Commits after `merged` on the milestone branch, newest first."""
    tips = [
        tip
        for ref in (f"refs/remotes/origin/{milestone}", f"refs/heads/{milestone}")
        if (tip := git.resolve(ref)) is not None and git.is_ancestor(merged, tip)
    ]
    for tip in tips:
        keep_milestone_tip(git, milestone, tip)
    if (kept := git.resolve(kept_milestone_ref(milestone))) is not None:
        tips.append(kept)
    if not tips:
        tips += git.text("for-each-ref", "--contains", merged, "--format=%(objectname)").split()
        tips += git.text("log", "-g", "--all", "--format=%H").split()
    tips += _recorded_commits(git, records)
    tips = list(dict.fromkeys(tips))
    if not tips:
        return []
    return git.text(
        "rev-list", "--ancestry-path", "--stdin", input="\n".join([*tips, f"^{merged}"])
    ).split()


def _milestone_landing(
    git: Git, records: Sequence[Record], phase: Phase, merged: str, tip: str
) -> str | None:
    """The default-branch commit that brought in the milestone content by squash or rebase."""
    milestone = landing_base_ref(phase)
    if not is_milestone_branch(milestone):
        return None
    fork = git.try_merge_base(merged, tip)
    if fork is None or not git.changed_paths(fork, merged):
        return None
    sources = [*_descendants(git, records, milestone, merged), merged]
    for landing, tree in _history(git, "--first-parent", f"{fork}..{tip}"):
        for source in sources:
            if _holds(git, landing, tree, source):
                return landing
    return None


def _check_problem(
    records: Sequence[Record], repair: Repair, phase: Phase, git: Git, merge_commit: str
) -> str:
    if not repair.source.startswith(CHECK_SOURCE):
        return ""
    check = repair.source.removeprefix(CHECK_SOURCE)
    branch, tip = _default_branch(git, phase)
    waiting = (
        f"waiting for check {check} to pass on {branch} at a commit that contains {merge_commit}"
    )
    merged = git.resolve(merge_commit)
    if tip is None or merged is None:
        return waiting
    corrected = corrected_ids(records, snapshot=False)
    revisions: list[str] = []
    for run in read_check_runs(records):
        if (
            run.id in corrected
            or run.check != check
            or run.result != "pass"
            or run.trigger not in AREA_TRIGGERS
        ):
            continue
        revision = git.resolve(run.revision)
        if revision is None or not git.is_ancestor(revision, tip):
            continue
        if git.is_ancestor(merged, revision):
            return ""
        revisions.append(revision)
    if not revisions or git.is_ancestor(merged, tip):
        return waiting
    fork = git.try_merge_base(merged, tip)
    if fork is None:
        return waiting
    later = [
        revision for revision in revisions if revision != fork and git.is_ancestor(fork, revision)
    ]
    if not later:
        return waiting
    landed = _milestone_landing(git, records, phase, merged, tip)
    if landed is not None and any(git.is_ancestor(landed, revision) for revision in later):
        return ""
    return waiting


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
