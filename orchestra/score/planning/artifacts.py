from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from orchestra.score.planning.blueprint import Blueprint, compute_contract_sha256
from orchestra.tools.artifacts import ArtifactError as ArtifactError
from orchestra.tools.artifacts import PinnedArtifact as PinnedArtifact
from orchestra.tools.artifacts import load_pinned_artifacts as load_pinned_artifacts
from orchestra.tools.artifacts import load_pinned_artifacts_with_bytes, read_artifact_bytes
from orchestra.tools.artifacts import render_pinned_artifacts as render_pinned_artifacts


def compute_blueprint_contract_sha256(
    root: Path, contract_body: str, artifact_paths: Sequence[str]
) -> str:
    return compute_contract_sha256(contract_body, read_artifact_bytes(root, artifact_paths))


def load_verified_blueprint_artifacts(
    root: Path, blueprint: Blueprint
) -> tuple[PinnedArtifact, ...]:
    loaded, artifact_bytes = load_pinned_artifacts_with_bytes(root, blueprint.artifacts)
    computed = compute_contract_sha256(blueprint.contract, artifact_bytes)
    if computed != blueprint.contract_sha256:
        raise ArtifactError(
            f"blueprint contract_sha256 mismatch for phase {blueprint.phase!r}: "
            f"expected {blueprint.contract_sha256}, computed {computed}"
        )
    return loaded
