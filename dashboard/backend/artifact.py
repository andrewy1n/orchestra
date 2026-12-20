"""Serve one artifact that the active blueprint of a phase lists."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import PurePosixPath

from orchestra.canon.project import Project
from orchestra.conductor.landing.landing import LandingPlaceError, phase_place
from orchestra.score.facts.detail_facts import PHASE_TYPE
from orchestra.score.planning.artifacts import mapped_artifact_bytes
from orchestra.score.planning.blueprint import current_blueprint
from orchestra.score.planning.phase import current_phase_model
from orchestra.tools import Git
from orchestra.tools.artifacts import ArtifactError, relative_path, resolve_pinned
from orchestra.views.read.pull_requests import PullRequestListing, phase_pull_request
from orchestra.views.read.records import list_records, records_by_effort
from orchestra.views.read.store import catalog_records

SANDBOX_HEADERS: dict[str, str] = {
    "Content-Security-Policy": (
        "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; "
        "style-src 'unsafe-inline'; img-src data:"
    ),
    "X-Content-Type-Options": "nosniff",
}

MEDIA_TYPES: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".css": "text/css; charset=utf-8",
    ".mmd": "text/plain; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
}
DEFAULT_MEDIA_TYPE = "application/octet-stream"


DEFAULT_NOT_FOUND = "artifact not found"
REMOTE = "origin"


class ArtifactNotFound(Exception):
    def __init__(self, message: str = DEFAULT_NOT_FOUND) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class ServedArtifact:
    content: bytes
    media_type: str


def media_type(path: str) -> str:
    return MEDIA_TYPES.get(PurePosixPath(path).suffix.lower(), DEFAULT_MEDIA_TYPE)


def _newer_base_ref(git: Git, base: str) -> str | None:
    local_ref = f"refs/heads/{base}"
    remote_ref = f"refs/remotes/{REMOTE}/{base}"
    local = git.resolve(local_ref)
    remote = git.resolve(remote_ref)
    if local is None:
        return remote_ref if remote is not None else None
    if remote is None or local == remote or git.is_ancestor(remote, local):
        return local_ref
    if git.is_ancestor(local, remote):
        return remote_ref
    raise ArtifactNotFound(
        f"local {base} and {REMOTE}/{base} have diverged; reconcile them in the landing repository"
    )


def _read_from_base(git: Git, base: str, relative: str) -> bytes:
    ref = _newer_base_ref(git, base)
    content = git.show_bytes(ref, relative) if ref is not None else None
    if content is None:
        raise ArtifactNotFound(
            f"artifact is not on {base} yet; fetch or pull {base} in the landing repository"
        )
    return content


def load_artifact(
    target: Project,
    effort: str,
    phase_subject: str,
    raw_path: str,
    pull_requests: PullRequestListing,
) -> ServedArtifact:
    """Return the bytes of a listed artifact, or raise ArtifactNotFound."""
    records = catalog_records(target)
    blueprint = current_blueprint(records, phase_subject)
    if blueprint is None or blueprint.effort != effort or raw_path not in blueprint.artifacts:
        raise ArtifactNotFound()
    phase = current_phase_model(
        phase_subject, records_by_effort(list_records(target, PHASE_TYPE)).get(effort, [])
    )
    if phase is None:
        raise ArtifactNotFound()
    try:
        relative = relative_path(raw_path)
        mapped = mapped_artifact_bytes(target, blueprint.contract_sha256, blueprint.artifacts)
        if mapped is not None:
            content = mapped[relative]
            return ServedArtifact(content, media_type(relative))
        place = phase_place(phase, target.project_root)
    except LandingPlaceError as error:
        raise ArtifactNotFound() from error
    except ArtifactError as error:
        raise ArtifactNotFound() from error
    try:
        merged = phase_pull_request(records, phase.record, target.project_root, pull_requests)
        if phase.record["lifecycle_state"] == "done" or (merged and merged.state == "merged"):
            content = _read_from_base(Git(place.repo), place.base, relative)
        elif place.worktree.is_dir():
            content = resolve_pinned(place.worktree, relative)[1].read_bytes()
        else:
            content = None
    except ArtifactError as error:
        raise ArtifactNotFound() from error
    if content is None:
        raise ArtifactNotFound()
    return ServedArtifact(content, media_type(relative))
