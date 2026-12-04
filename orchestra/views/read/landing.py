"""Read-only phase Landing git state for the dashboard."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from orchestra.conductor.landing.landing import place_of_body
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


def landing_branch(body: str, subject: str, root: Path) -> str | None:
    """Branch name from a phase body Landing section, or None when absent."""
    place = place_of_body(subject, body, root)
    return None if place is None else place.branch


def rev_parse_token(root: Path, *refs: str) -> str | None:
    """Joined object names for refs, or None on failure."""
    if not refs:
        return None
    try:
        return Git(root, timeout=_TIMEOUT).resolve_refs(*refs)
    except ToolError:
        return None


def require_ref(root: Path, ref: str) -> str | None:
    """Object name of ref, or None when the ref is missing. Raises ToolError when git fails."""
    return Git(root, timeout=_TIMEOUT).find_ref(ref, outside_is_missing=True)


def phase_landing(root: Path, body: str, subject: str) -> Landing | None:
    place = place_of_body(subject, body, root)
    if place is None:
        return None
    return Landing(
        place.branch, branch_state(place.repo, place.branch, place.base, timeout=_TIMEOUT)
    )


def require_branch_read(state: BranchState) -> None:
    """Raise ModelError when git fails; a missing base branch or repository is not a failure."""
    if isinstance(state, ReadFailed) and not (state.base_missing or state.outside_repository):
        raise ModelError(state.reason)


def require_phase_landing(root: Path, body: str, subject: str) -> Landing | None:
    """Raise ModelError when git fails; a missing base branch is not a failure."""
    found = phase_landing(root, body, subject)
    if found is not None:
        require_branch_read(found.state)
    return found
