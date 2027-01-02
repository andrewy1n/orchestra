"""Read-only phase Landing git state for the dashboard."""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass
from pathlib import Path

from orchestra.conductor.landing.landing import LandingPlace, LandingPlaceError, phase_place
from orchestra.score.planning.phase import Phase
from orchestra.tools.errors import ToolError
from orchestra.tools.git import (
    BranchState,
    Git,
    Merged,
    ReadFailed,
    Unmerged,
    branch_state,
)
from orchestra.views.read.store import ModelError

_TIMEOUT = 2

RefReader = Callable[[Path, str], str | None]


@dataclass(frozen=True)
class Landing:
    branch: str
    state: BranchState

    @property
    def exists(self) -> bool:
        return isinstance(self.state, (Merged, Unmerged))

    @property
    def merged(self) -> bool:
        return isinstance(self.state, Merged)

    @property
    def ahead(self) -> int:
        return self.state.ahead if isinstance(self.state, Unmerged) else 0

    @property
    def head(self) -> str:
        return self.state.head if isinstance(self.state, (Merged, Unmerged)) else ""

    @property
    def read_failure(self) -> str | None:
        return self.state.reason if isinstance(self.state, ReadFailed) else None


def _place(phase: Phase, root: Path) -> LandingPlace | None:
    try:
        return phase_place(phase, root)
    # nosemgrep: orchestra.fail-loud-except -- a phase with no landing section has no place
    except LandingPlaceError:
        return None


def landing_branch(phase: Phase, root: Path) -> str | None:
    """Branch name from a phase body Landing section, or None when absent."""
    place = _place(phase, root)
    return None if place is None else place.branch


def rev_parse_token(root: Path, *refs: str) -> str | None:
    """Joined object names for refs, or None on failure."""
    if not refs:
        return None
    try:
        return Git(root, timeout=_TIMEOUT).resolve_refs(*refs)
    # nosemgrep: orchestra.fail-loud-except -- None marks unreadable refs, so nothing is cached
    except ToolError:
        return None


_REF_RULES = (
    "{}",
    "refs/{}",
    "refs/tags/{}",
    "refs/heads/{}",
    "refs/remotes/{}",
    "refs/remotes/{}/HEAD",
)


def read_refs(root: Path, refs: Collection[str], *, strict: bool = False) -> dict[str, str | None]:
    """Object names for refs from one for-each-ref call; a missing ref maps to None.

    A short ref resolves with the same precedence as rev-parse. Only branch, tag and remote
    refs resolve: HEAD and other pseudo-refs read as missing. When strict is false, a git
    failure reads every ref as missing.
    """
    wanted = sorted(set(refs))
    if not wanted:
        return {}
    if not root.is_dir():
        return dict.fromkeys(wanted)
    patterns = sorted({rule.format(ref) for ref in wanted for rule in _REF_RULES})
    try:
        found = Git(root, timeout=_TIMEOUT).ref_names(*patterns)
    except ToolError as error:
        if strict and not _outside_repository(error):
            raise
        return dict.fromkeys(wanted)
    return {
        ref: next(
            (found[name] for name in (rule.format(ref) for rule in _REF_RULES) if name in found),
            None,
        )
        for ref in wanted
    }


def _outside_repository(error: ToolError) -> bool:
    return error.returncode == 128 and "not a git repository" in error.stderr


def phase_landing(root: Path, phase: Phase) -> Landing | None:
    place = _place(phase, root)
    if place is None:
        return None
    return Landing(
        place.branch, branch_state(place.repo, place.branch, place.base, timeout=_TIMEOUT)
    )


def require_branch_read(state: BranchState) -> None:
    """Raise ModelError when git fails; a missing base branch or repository is not a failure."""
    if isinstance(state, ReadFailed) and not (state.base_missing or state.outside_repository):
        raise ModelError(state.reason)
