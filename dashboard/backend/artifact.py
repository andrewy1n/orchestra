"""Serve phase artifacts and verified artifact library revisions."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import PurePosixPath

from orchestra.canon.errors import StoreError
from orchestra.canon.payload_view import payload_field
from orchestra.canon.project import Project
from orchestra.conductor.landing.landing import LandingPlaceError, phase_place
from orchestra.score.facts.detail_facts import PHASE_TYPE
from orchestra.score.planning.artifact_records import ARTIFACT_TYPE
from orchestra.score.planning.artifacts import (
    mapped_artifact_bytes,
    resolve_artifact_pins,
    verify_blueprint_contract,
)
from orchestra.score.planning.blueprint import Blueprint, current_blueprint
from orchestra.score.planning.phase import current_phase_model
from orchestra.tools import Git
from orchestra.tools.artifacts import ArtifactError, relative_path, resolve_pinned
from orchestra.tools.errors import OrchestraError
from orchestra.views.read.artifacts import revision_content
from orchestra.views.read.blueprint import artifact_locator
from orchestra.views.read.pull_requests import PullRequestListing, phase_pull_request
from orchestra.views.read.records import list_records, records_by_effort
from orchestra.views.read.store import catalog_records

SANDBOX_HEADERS: dict[str, str] = {
    "Content-Security-Policy": (
        "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; "
        "style-src 'unsafe-inline'; img-src data:; media-src data:"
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
FORMAT_MEDIA_TYPES: dict[str, str] = {
    "markdown": "text/markdown; charset=utf-8",
    "html": "text/html; charset=utf-8",
    "mermaid": "text/plain; charset=utf-8",
    "json": "application/json",
    "text": "text/plain; charset=utf-8",
    "svg": "image/svg+xml",
    "png": "image/png",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
}
DEFAULT_MEDIA_TYPE = "application/octet-stream"


DEFAULT_NOT_FOUND = "artifact not found"
REMOTE = "origin"


class ArtifactNotFound(OrchestraError):
    def __init__(self, message: str = DEFAULT_NOT_FOUND) -> None:
        super().__init__(message)
        self.message = message


@dataclass(frozen=True)
class ServedArtifact:
    content: bytes
    media_type: str


def media_type(path: str) -> str:
    return MEDIA_TYPES.get(PurePosixPath(path).suffix.lower(), DEFAULT_MEDIA_TYPE)


def load_artifact_revision(target: Project, revision: str) -> ServedArtifact:
    content = revision_content(target, revision)
    return ServedArtifact(content.data, FORMAT_MEDIA_TYPES[content.format])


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


def _load_pinned(target: Project, blueprint: Blueprint, locator: str) -> ServedArtifact:
    record_id, separator, _ = locator.rpartition(".")
    if not separator or record_id not in blueprint.artifact_pins:
        raise ArtifactNotFound()
    try:
        record = target.get(record_id, ARTIFACT_TYPE)
        format_name = payload_field(record, "format")
        if (
            not isinstance(format_name, str)
            or format_name not in FORMAT_MEDIA_TYPES
            or artifact_locator(record) != locator
        ):
            raise ArtifactNotFound()
        _, contents = resolve_artifact_pins(target, blueprint.artifact_pins)
        verify_blueprint_contract(blueprint, pinned_contents=contents)
    except (StoreError, ArtifactError) as error:
        raise ArtifactNotFound() from error
    return ServedArtifact(contents[record_id], FORMAT_MEDIA_TYPES[format_name])


def load_artifact(
    target: Project,
    effort: str,
    phase_subject: str,
    raw_path: str,
    read_pull_requests: Callable[[], PullRequestListing],
) -> ServedArtifact:
    """Return the bytes of a listed artifact, or raise ArtifactNotFound."""
    records = catalog_records(target)
    blueprint = current_blueprint(records, phase_subject)
    if blueprint is None or blueprint.effort != effort:
        raise ArtifactNotFound()
    if blueprint.artifact_pins:
        return _load_pinned(target, blueprint, raw_path)
    if raw_path not in blueprint.artifacts:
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
            verify_blueprint_contract(blueprint, artifact_contents=mapped)
            content = mapped[relative]
            return ServedArtifact(content, media_type(relative))
        place = phase_place(phase, target.project_root)
    except (LandingPlaceError, ArtifactError, StoreError) as error:
        raise ArtifactNotFound() from error
    try:
        merged = phase_pull_request(
            records, phase.record, target.project_root, read_pull_requests()
        )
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
