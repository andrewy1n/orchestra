from __future__ import annotations

import base64
import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from orchestra.canon.backend import open_backend
from orchestra.canon.content import content_digest
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.project import Project, open_store
from orchestra.canon.sync import init_store
from orchestra.canon.types import JsonValue, Record
from orchestra.cli import main
from orchestra.score.planning.artifact_records import publish
from orchestra.score.planning.artifacts import (
    ArtifactError,
    compute_blueprint_contract_sha256,
    load_verified_blueprint_artifacts,
    render_pinned_artifacts,
    resolve_artifact_pins,
)
from orchestra.score.planning.blueprint import read_blueprint

CONTRACT = "R1: Keep it."
BODY = f"## Contract\n\n{CONTRACT}\n\n## Implementation Plan\n\nUse artifacts.\n"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR42mNgYGAAAAAEAAHI6uv5AAAAAElFTkSuQmCC"
)


@pytest.fixture
def project(tmp_path: Path) -> Project:
    store = tmp_path / ".canon"
    init_store(open_backend(store), ["score"])
    return open_store(tmp_path, store=store)


def _record(digest: str, **fields: JsonValue) -> Record:
    return {
        "id": "blueprint",
        "record_type": "score:blueprint",
        "subject": "phase",
        "lifecycle_state": "active",
        "relationships": {},
        "revision": "revision",
        "recorded_at": "2026-01-01T00:00:00Z",
        "body": BODY,
        "payload": {
            "phase": "phase",
            "effort": "effort",
            "domain": "general",
            "requirements": ["R1"],
            "contract_sha256": digest,
            **fields,
        },
    }


def test_pins_survive_successors_and_repin_changes_hash(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    root = project.project_root
    path = root / "design.md"
    data = b"# Design\r\n"
    first = publish(project, "design", path, data)["id"]
    image = publish(project, "preview", root / "preview.png", PNG)["id"]
    body = root / "blueprint.md"
    body.write_text(BODY, encoding="utf-8")
    args = ["blueprint-hash", str(body), "--store", str(root), "--artifact-id", image]
    assert main([*args, "--artifact-id", first]) == 0
    digest = capsys.readouterr().out.strip()

    assert (
        compute_blueprint_contract_sha256(
            root, CONTRACT, artifact_pins=[first, image], project=project
        )
        == digest
    )
    same = publish(project, "design", path, data, title="Revised title", supersedes=first)["id"]
    changed = publish(project, "design", path, b"# Changed", supersedes=same)["id"]
    for revision in (same, changed):
        assert main([*args, "--artifact-id", revision]) == 0
        assert capsys.readouterr().out.strip() != digest

    blueprint = read_blueprint(_record(digest, artifact_pins=[image, first]))
    verified = load_verified_blueprint_artifacts(root, blueprint, project=project)
    assert [artifact.path for artifact in verified] == sorted([first, image])
    assert {artifact.path: artifact.text for artifact in verified} == {
        first: data.decode(),
        image: None,
    }
    assert "Binary artifact" in render_pinned_artifacts(verified)
    assert resolve_artifact_pins(project, [image])[1] == {image: PNG}
    with pytest.raises(ArtifactError, match="contract_sha256 mismatch"):
        load_verified_blueprint_artifacts(
            root, read_blueprint(_record(digest, artifact_pins=[image, changed])), project=project
        )
    assert main([*args, "--artifact-id", image]) == 2
    assert "duplicate" in capsys.readouterr().err


def test_rejects_invalid_pin_inputs(project: Project) -> None:
    root = project.project_root
    revision = publish(project, "design", root / "design.txt", b"Design")["id"]
    other_type = project.create(
        record_type="score:effort", subject="effort", payload={"goal": "Design"}
    )["id"]
    for pins, match in (
        ([revision, revision], "duplicate"),
        (["design"], "unsafe record id"),
        (["rec-00000000-0000-4000-8000-000000000000"], "unknown record"),
        ([other_type], "not 'score:artifact'"),
    ):
        with pytest.raises(ArtifactError, match=match):
            compute_blueprint_contract_sha256(root, CONTRACT, artifact_pins=pins, project=project)
    with pytest.raises(ArtifactError, match="cannot mix"):
        compute_blueprint_contract_sha256(
            root, CONTRACT, ["design.txt"], artifact_pins=[revision], project=project
        )
    with pytest.raises(RecordShapeError, match="cannot mix"):
        read_blueprint(_record("digest", artifacts=["design.txt"], artifact_pins=[revision]))
    with pytest.raises(RecordShapeError, match="duplicate"):
        read_blueprint(_record("digest", artifact_pins=[revision, revision]))
    with pytest.raises(RecordShapeError, match="list of strings"):
        read_blueprint(_record("digest", artifact_pins=[1]))


@pytest.mark.parametrize("problem", ["missing content", "content digest mismatch"])
def test_rejects_missing_or_changed_store_bytes(project: Project, problem: str) -> None:
    root = project.project_root
    data = b"Original"
    pin = publish(project, "design", root / "design.txt", data)["id"]
    digest = compute_blueprint_contract_sha256(root, CONTRACT, artifact_pins=[pin], project=project)
    blueprint = read_blueprint(_record(digest, artifact_pins=[pin]))
    with closing(sqlite3.connect(project.store_path / "canon.db", isolation_level=None)) as db:
        if problem == "missing content":
            db.execute("DELETE FROM content WHERE digest=?", (content_digest(data),))
        else:
            db.execute(
                "UPDATE content SET data=? WHERE digest=?", (b"Modified", content_digest(data))
            )
    with pytest.raises(ArtifactError, match=problem):
        load_verified_blueprint_artifacts(root, blueprint, project=project)
    with pytest.raises(ArtifactError, match=problem):
        compute_blueprint_contract_sha256(root, CONTRACT, artifact_pins=[pin], project=project)


@pytest.mark.parametrize("with_artifact", [False, True])
def test_legacy_framing_and_verification(tmp_path: Path, with_artifact: bool) -> None:
    path = tmp_path / "note.txt"
    path.write_bytes(b"hello\r\n")
    paths = ["note.txt"] if with_artifact else []
    parts = (b"note.txt", b"hello\r\n") if with_artifact else ()
    frames = (b"contract", CONTRACT.encode(), *parts)
    digest = hashlib.sha256(b"".join(len(p).to_bytes(8, "big") + p for p in frames))
    expected = f"sha256:{digest.hexdigest()}"
    assert compute_blueprint_contract_sha256(tmp_path, f"\r\n{CONTRACT}  \r\n", paths) == expected
    blueprint = read_blueprint(_record(expected, artifacts=[*paths]))
    assert [item.path for item in load_verified_blueprint_artifacts(tmp_path, blueprint)] == paths
    if not with_artifact:
        return
    with pytest.raises(ArtifactError, match="duplicate"):
        compute_blueprint_contract_sha256(tmp_path, CONTRACT, ["note.txt", "./note.txt"])
    path.write_bytes(b"changed")
    with pytest.raises(ArtifactError, match="contract_sha256 mismatch"):
        load_verified_blueprint_artifacts(tmp_path, blueprint)
    path.unlink()
    with pytest.raises(ArtifactError, match="missing pinned artifact"):
        load_verified_blueprint_artifacts(tmp_path, blueprint)
