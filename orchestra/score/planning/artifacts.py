from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from orchestra.canon.errors import StoreError
from orchestra.canon.payload_view import payload_field
from orchestra.canon.project import Project
from orchestra.score.planning.artifact_records import ARTIFACT_TYPE, FORMATS
from orchestra.score.planning.blueprint import Blueprint, compute_contract_sha256
from orchestra.tools.artifacts import ArtifactError as ArtifactError
from orchestra.tools.artifacts import PinnedArtifact as PinnedArtifact
from orchestra.tools.artifacts import load_pinned_artifacts as load_pinned_artifacts
from orchestra.tools.artifacts import load_pinned_artifacts_with_bytes, read_artifact_bytes
from orchestra.tools.artifacts import render_pinned_artifacts as render_pinned_artifacts


def resolve_artifact_pins(
    project: Project, artifact_pins: Sequence[str]
) -> tuple[tuple[PinnedArtifact, ...], dict[str, bytes]]:
    if len(set(artifact_pins)) != len(artifact_pins):
        raise ArtifactError("duplicate artifact revision pins")
    loaded: list[PinnedArtifact] = []
    contents: dict[str, bytes] = {}
    for record_id in sorted(artifact_pins):
        try:
            record = project.get(record_id, ARTIFACT_TYPE)
            digest = payload_field(record, "digest")
            if not isinstance(digest, str):
                raise StoreError("missing content digest")
            data = project.read_content(digest)
            byte_count = payload_field(record, "byte_count")
            if type(byte_count) is not int or len(data) != byte_count:
                raise StoreError("incorrect byte count")
            format_name = payload_field(record, "format")
            if format_name not in FORMATS:
                raise StoreError(f"invalid artifact format {format_name!r}")
        except StoreError as exc:
            raise ArtifactError(f"artifact revision {record_id}: {exc}") from exc
        contents[record_id] = data
        loaded.append(
            PinnedArtifact.from_bytes(
                record_id, data, binary=format_name in {"png", "jpeg", "webp"}
            )
        )
    return tuple(loaded), contents


def _native_artifacts(
    project: Project | None, artifact_paths: Sequence[str], artifact_pins: Sequence[str]
) -> tuple[tuple[PinnedArtifact, ...], dict[str, bytes]]:
    if artifact_paths:
        raise ArtifactError("cannot mix pinned artifact paths and revision IDs")
    if project is None:
        raise ArtifactError("a project store is required for artifact revision pins")
    return resolve_artifact_pins(project, artifact_pins)


def compute_blueprint_contract_sha256(
    root: Path,
    contract_body: str,
    artifact_paths: Sequence[str] = (),
    *,
    artifact_pins: Sequence[str] = (),
    project: Project | None = None,
) -> str:
    if artifact_pins:
        _, contents = _native_artifacts(project, artifact_paths, artifact_pins)
        return compute_contract_sha256(contract_body, pinned_contents=contents)
    return compute_contract_sha256(contract_body, read_artifact_bytes(root, artifact_paths))


def load_verified_blueprint_artifacts(
    root: Path, blueprint: Blueprint, *, project: Project | None = None
) -> tuple[PinnedArtifact, ...]:
    if blueprint.artifact_pins:
        loaded, contents = _native_artifacts(project, blueprint.artifacts, blueprint.artifact_pins)
        computed = compute_contract_sha256(blueprint.contract, pinned_contents=contents)
    else:
        loaded, contents = load_pinned_artifacts_with_bytes(root, blueprint.artifacts)
        computed = compute_contract_sha256(blueprint.contract, contents)
    if computed != blueprint.contract_sha256:
        raise ArtifactError(
            f"blueprint contract_sha256 mismatch for phase {blueprint.phase!r}: "
            f"expected {blueprint.contract_sha256}, computed {computed}"
        )
    return loaded
