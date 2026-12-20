from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from functools import partial
from pathlib import Path

from orchestra.canon.errors import StoreError, StoreNotInitializedError
from orchestra.canon.payload_view import payload_field
from orchestra.canon.project import Project, StoreBindingError, find_read_only_store
from orchestra.canon.types import Record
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
    return resolve_artifact_revisions(
        artifact_pins, partial(project.get, record_type=ARTIFACT_TYPE), project.read_content
    )


def resolve_artifact_revisions(
    artifact_pins: Sequence[str],
    read_record: Callable[[str], Record],
    read_content: Callable[[str], bytes],
) -> tuple[tuple[PinnedArtifact, ...], dict[str, bytes]]:
    if len(set(artifact_pins)) != len(artifact_pins):
        raise ArtifactError("duplicate artifact revision pins")
    loaded: list[PinnedArtifact] = []
    contents: dict[str, bytes] = {}
    for record_id in sorted(artifact_pins):
        try:
            record = read_record(record_id)
            if record["record_type"] != ARTIFACT_TYPE:
                raise StoreError(f"expected a {ARTIFACT_TYPE} record")
            digest = payload_field(record, "digest")
            if not isinstance(digest, str):
                raise StoreError("missing content digest")
            data = read_content(digest)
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
                record_id,
                data,
                binary=format_name in {"png", "jpeg", "webp"},
                revision_id=record_id,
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


def parse_artifact_mappings(records: Iterable[Record]) -> list[dict[str, str]]:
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


def mapping_records(project: Project) -> list[dict[str, str]]:
    if MAPPING_TYPE not in project.schemas().types:
        return []
    return parse_artifact_mappings(project.list(MAPPING_TYPE))


def select_artifact_mappings(
    mappings: Iterable[dict[str, str]], contract_sha256: str, artifact_paths: Sequence[str]
) -> dict[str, dict[str, str]]:
    mappings = [item for item in mappings if item["contract_sha256"] == contract_sha256]
    if not mappings:
        return {}
    wanted = tuple(relative_path(path) for path in artifact_paths)
    by_path = {item["path"]: item for item in mappings}
    missing = [path for path in wanted if path not in by_path]
    extra = [path for path in by_path if path not in wanted]
    if missing or extra or len(by_path) != len(mappings) or len(set(wanted)) != len(wanted):
        raise ArtifactError(
            "incomplete or conflicting artifact mappings for contract " + contract_sha256
        )
    return {path: by_path[path] for path in wanted}


def resolve_mapped_artifact_bytes(
    mappings: dict[str, dict[str, str]],
    read_record: Callable[[str], Record],
    read_content: Callable[[str], bytes],
) -> dict[str, bytes]:
    return {
        path: data for path, _, data in _read_mapped_artifacts(mappings, read_record, read_content)
    }


def _read_mapped_artifacts(
    mappings: dict[str, dict[str, str]],
    read_record: Callable[[str], Record],
    read_content: Callable[[str], bytes],
) -> Iterator[tuple[str, Record, bytes]]:
    for path, mapping in mappings.items():
        record_id = mapping["artifact"]
        try:
            record = read_record(record_id)
            digest = payload_field(record, "digest")
            if not isinstance(digest, str):
                raise StoreError("missing content digest")
            data = read_content(digest)
            byte_count = payload_field(record, "byte_count")
            if type(byte_count) is not int or len(data) != byte_count:
                raise StoreError("incorrect byte count")
        except StoreError as exc:
            raise ArtifactError(f"mapped artifact {path} ({record_id}): {exc}") from exc
        yield path, record, data


def mapped_artifact_bytes(
    project: Project, contract_sha256: str, artifact_paths: Sequence[str]
) -> dict[str, bytes] | None:
    mappings = select_artifact_mappings(mapping_records(project), contract_sha256, artifact_paths)
    if not mappings:
        return None
    return resolve_mapped_artifact_bytes(
        mappings, partial(project.get, record_type=ARTIFACT_TYPE), project.read_content
    )


def _mapped_artifacts(
    blueprint: Blueprint,
    project: Project | None,
) -> tuple[tuple[PinnedArtifact, ...], dict[str, bytes]] | None:
    if project is None:
        return None
    mappings = select_artifact_mappings(
        mapping_records(project), blueprint.contract_sha256, blueprint.artifacts
    )
    if not mappings:
        return None
    loaded: list[PinnedArtifact] = []
    contents: dict[str, bytes] = {}
    for path, record, data in _read_mapped_artifacts(
        mappings, partial(project.get, record_type=ARTIFACT_TYPE), project.read_content
    ):
        contents[path] = data
        format_name = payload_field(record, "format")
        loaded.append(
            PinnedArtifact.from_bytes(
                path,
                data,
                binary=format_name in {"png", "jpeg", "webp"},
                revision_id=record["id"],
            )
        )
    return tuple(loaded), contents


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
    root: Path | None, blueprint: Blueprint, *, project: Project | None = None
) -> tuple[PinnedArtifact, ...]:
    if project is None and root is not None and (blueprint.artifacts or blueprint.artifact_pins):
        try:
            project = find_read_only_store(root)
        except (StoreBindingError, StoreNotInitializedError) as exc:
            raise ArtifactError(str(exc)) from exc
    if blueprint.artifact_pins:
        loaded, contents = _native_artifacts(project, blueprint.artifacts, blueprint.artifact_pins)
        verify_blueprint_contract(blueprint, pinned_contents=contents)
    else:
        mapped = _mapped_artifacts(blueprint, project) if blueprint.artifacts else None
        if mapped is not None:
            loaded, contents = mapped
        elif root is None:
            raise ArtifactError(
                "project root is required to verify blueprint contract and load pinned artifacts"
            )
        else:
            loaded, contents = load_pinned_artifacts_with_bytes(root, blueprint.artifacts)
        verify_blueprint_contract(blueprint, artifact_contents=contents)
    return loaded


def verify_blueprint_contract(
    blueprint: Blueprint,
    *,
    artifact_contents: Mapping[str, bytes] | None = None,
    pinned_contents: Mapping[str, bytes] | None = None,
) -> None:
    computed = compute_contract_sha256(
        blueprint.contract, artifact_contents, pinned_contents=pinned_contents
    )
    if computed != blueprint.contract_sha256:
        raise ArtifactError(
            f"blueprint contract_sha256 mismatch for phase {blueprint.phase!r}: "
            f"expected {blueprint.contract_sha256}, computed {computed}"
        )
