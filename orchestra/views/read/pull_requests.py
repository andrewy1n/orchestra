"""Match listed GitHub pull requests to phases."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path

from orchestra.canon.types import Record
from orchestra.conductor.landing.landing import LandingPlaceError, latest_pull_request, phase_place
from orchestra.conductor.phases.progress.phase_progress import PhasePullRequest, PullRequestState
from orchestra.score.planning.phase import read_phase
from orchestra.tools import Git
from orchestra.tools.github import GitHubPullRequest

PullRequestListing = tuple[GitHubPullRequest, ...]


def listing_version(pull_requests: PullRequestListing) -> str:
    """Return a digest of what a page shows, or an empty string for an empty listing."""
    if not pull_requests:
        return ""
    shown = sorted(
        (
            found.number,
            found.state,
            found.is_draft,
            str(found.merged_at),
            found.url,
            found.head_branch,
            found.title,
            found.additions,
            found.deletions,
        )
        for found in pull_requests
    )
    return hashlib.sha256(repr(shown).encode()).hexdigest()[:16]


def _state(found: GitHubPullRequest) -> PullRequestState:
    match found.state:
        case "OPEN":
            return "draft" if found.is_draft else "open"
        case "MERGED":
            return "merged"
        case "CLOSED":
            return "closed"


def _open_on_branch(pull_requests: PullRequestListing, branch: str) -> GitHubPullRequest | None:
    return max(
        (found for found in pull_requests if found.head_branch == branch and found.state == "OPEN"),
        key=lambda found: found.number,
        default=None,
    )


def _same_repository(repo: Path, root: Path) -> bool:
    if repo.resolve() == root.resolve():
        return True
    if not repo.is_dir():
        return False
    primary = Git(root).find_primary_checkout()
    return primary is not None and Git(repo).find_primary_checkout() == primary


def phase_pull_request(
    records: Sequence[Record], record: Record, root: Path, pull_requests: PullRequestListing
) -> PhasePullRequest | None:
    """Return the pull request of a phase. A done phase reads only its landing record."""
    landing = latest_pull_request(records, record["subject"])
    if record["lifecycle_state"] == "done":
        return PhasePullRequest(landing.number, landing.url, "merged") if landing else None
    try:
        place = phase_place(read_phase(record), root)
    except LandingPlaceError:
        return PhasePullRequest(landing.number, landing.url, "unknown") if landing else None
    listed = pull_requests if _same_repository(place.repo, root) else ()
    found = next(
        (item for item in listed if landing is not None and item.number == landing.number), None
    ) or _open_on_branch(listed, place.branch)
    if found is not None:
        return PhasePullRequest(found.number, found.url, _state(found), found.merged_at)
    return PhasePullRequest(landing.number, landing.url, "unknown") if landing else None
