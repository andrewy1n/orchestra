from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from orchestra.canon.errors import StoreError
from orchestra.canon.payload_view import payload_field
from orchestra.canon.project import NoArtifactStoreError, Project
from orchestra.canon.workspace import Access, StoreNotReady, Workspace
from orchestra.score.planning.artifact_records import ARTIFACT_TYPE, FORMATS
from orchestra.score.planning.blueprint import Blueprint, compute_contract_sha256
from orchestra.tools.artifacts import ArtifactError as ArtifactError
from orchestra.tools.artifacts import PinnedArtifact as PinnedArtifact
from orchestra.tools.artifacts import load_pinned_artifacts as load_pinned_artifacts
from orchestra.tools.artifacts import (
    load_pinned_artifacts_with_bytes,
    read_artifact_bytes,
    relative_path,
)
from orchestra.tools.artifacts import render_pinned_artifacts as render_pinned_artifacts

MAPPING_TYPE = "score:artifact-mapping"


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


def mapping_records(project: Project) -> list[dict[str, str]]:
    if MAPPING_TYPE not in project.schemas().types:
        return []
    records = project.list(MAPPING_TYPE)
    found: list[dict[str, str]] = []
    for record in records:
        if record["lifecycle_state"] != "active":
            continue
        contract = payload_field(record, "contract_sha256")
        path = payload_field(record, "path")
        artifact = payload_field(record, "artifact")
        if (
            not isinstance(contract, str)
            or not isinstance(path, str)
            or not isinstance(artifact, str)
        ):
            raise ArtifactError(f"damaged artifact mapping {record['id']}")
        found.append(
            {
                "id": record["id"],
                "contract_sha256": contract,
                "path": path,
                "artifact": artifact,
            }
        )
    return found


def mapped_artifact_bytes(
    project: Project, contract_sha256: str, artifact_paths: Sequence[str]
) -> dict[str, bytes] | None:
    mappings = [
        item for item in mapping_records(project) if item["contract_sha256"] == contract_sha256
    ]
    if not mappings:
        return None
    wanted = tuple(relative_path(path) for path in artifact_paths)
    by_path = {item["path"]: item["artifact"] for item in mappings}
    missing = [path for path in wanted if path not in by_path]
    extra = [path for path in by_path if path not in wanted]
    if missing or extra or len(by_path) != len(mappings):
        raise ArtifactError(
            "incomplete or conflicting artifact mappings for contract " + contract_sha256
        )
    contents: dict[str, bytes] = {}
    for path in wanted:
        record_id = by_path[path]
        try:
            record = project.get(record_id, ARTIFACT_TYPE)
            digest = payload_field(record, "digest")
            if not isinstance(digest, str):
                raise StoreError("missing content digest")
            data = project.read_content(digest)
            byte_count = payload_field(record, "byte_count")
            if type(byte_count) is not int or len(data) != byte_count:
                raise StoreError("incorrect byte count")
        except StoreError as exc:
            raise ArtifactError(f"mapped artifact {path} ({record_id}): {exc}") from exc
        contents[path] = data
    return contents


def _mapped_artifacts(
    blueprint: Blueprint,
    project: Project | None,
) -> tuple[tuple[PinnedArtifact, ...], dict[str, bytes]] | None:
    if project is None:
        return None
    contents = mapped_artifact_bytes(project, blueprint.contract_sha256, blueprint.artifacts)
    if contents is None:
        return None
    loaded = tuple(PinnedArtifact.from_bytes(path, data) for path, data in contents.items())
    return loaded, contents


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
    if project is None and (blueprint.artifacts or blueprint.artifact_pins):
        try:
            project = Workspace(root=root, access=Access.READ).open()
        except StoreNotReady as exc:
            if not isinstance(exc.cause, NoArtifactStoreError):
                raise ArtifactError(str(exc)) from exc
    if blueprint.artifact_pins:
        loaded, contents = _native_artifacts(project, blueprint.artifacts, blueprint.artifact_pins)
        computed = compute_contract_sha256(blueprint.contract, pinned_contents=contents)
    else:
        mapped = _mapped_artifacts(blueprint, project) if blueprint.artifacts else None
        if mapped is not None:
            loaded, contents = mapped
            computed = compute_contract_sha256(blueprint.contract, contents)
        else:
            loaded, contents = load_pinned_artifacts_with_bytes(root, blueprint.artifacts)
            computed = compute_contract_sha256(blueprint.contract, contents)
    if computed != blueprint.contract_sha256:
        raise ArtifactError(
            f"blueprint contract_sha256 mismatch for phase {blueprint.phase!r}: "
            f"expected {blueprint.contract_sha256}, computed {computed}"
        )
    return loaded
