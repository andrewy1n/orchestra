"""Diff of a phase head against the fork point of its Landing base."""

from __future__ import annotations

from dataclasses import dataclass

from orchestra.tools import Git


@dataclass(frozen=True)
class Unavailable:
    reason: str


@dataclass(frozen=True)
class PhaseDiff:
    fork: str
    paths: tuple[str, ...]
    present: tuple[str, ...]


def phase_diff(git: Git, base: str, head: str) -> PhaseDiff | Unavailable:
    head_commit = git.resolve(head)
    if head_commit is None:
        return Unavailable(f"{head} does not resolve")
    base_commit = git.resolve(base)
    if base_commit is None:
        return Unavailable(f"base ref {base!r} does not resolve")
    fork = git.try_merge_base(head_commit, base_commit)
    if fork is None:
        return Unavailable(f"git merge-base {head_commit} {base_commit} failed")
    changed: list[tuple[str, ...]] = []
    for selection in ((), ("--diff-filter=d",)):
        diff = git.run(
            "diff", "--name-only", "--no-renames", "-z", *selection, f"{fork}..{head_commit}"
        )
        if diff.returncode != 0:
            return Unavailable(f"git diff {fork}..{head_commit} failed: {diff.stderr.strip()}")
        changed.append(tuple(sorted({path for path in diff.stdout.split("\0") if path})))
    return PhaseDiff(fork, changed[0], changed[1])
