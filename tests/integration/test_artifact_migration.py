from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort

from orchestra.canon.backend import open_backend
from orchestra.canon.content import content_digest
from orchestra.canon.project import Project, open_store
from orchestra.cli import main
from orchestra.score.planning.artifact_migration import (
    DECISIONS_SUBJECT,
    extract_locked_input,
    migrate_artifacts,
    restore_heading_levels,
)
from orchestra.score.planning.artifacts import (
    ArtifactError,
    compute_blueprint_contract_sha256,
    load_verified_blueprint_artifacts,
)
from orchestra.score.planning.blueprint import read_blueprint

CONTRACT = "R1: Keep historical pins."
PATH = ".orchestra/artifacts/p1/note.md"
V1 = b"# Note\n\noriginal approval\n"
V2 = b"# Note\n\nlater rewrite\n"
V3 = b"# Note\n\nsecond approval\n"
DEMOTED = """\
### Planning System — Decisions

Locked input for phase 69.

#### Decisions

1. Keep the revised design.
"""
RESTORED = """\
# Planning System — Decisions

Locked input for phase 69.

## Decisions

1. Keep the revised design.
"""


def _git(root: Path, *args: str) -> None:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    )
    if result.returncode:
        raise RuntimeError(result.stdout + result.stderr)


def _commit(root: Path, relative: str, data: bytes, message: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    _git(root, "add", relative)
    _git(root, "commit", "-qm", message)


def _blueprint_body() -> str:
    return f"## Contract\n\n{CONTRACT}\n\n## Implementation Plan\n\nImport the historical pin.\n"


def _seed_history(project: Project, data: bytes = V1, *, path: str = PATH) -> str:
    digest = compute_blueprint_contract_sha256(project.project_root, CONTRACT, [path])
    create(
        project,
        "score:blueprint",
        "p1",
        {
            "phase": "p1",
            "effort": "alpha",
            "domain": "general",
            "requirements": ["R1"],
            "artifacts": [path],
            "contract_sha256": digest,
            "template_version": 1,
        },
        body=_blueprint_body(),
    )
    return digest


def _seed_milestone(project: Project, goal: str = DEMOTED) -> None:
    create(
        project,
        "score:milestone",
        "planning-system",
        {"title": "Planning system", "ordinal": 1, "effort": "alpha"},
        body=f"## Goal\n\n{goal}\n## Exit criteria\n\nThe design is pinned.\n",
    )


@pytest.fixture
def project(tmp_path: Path) -> Project:
    store = make_project(tmp_path / "repo")
    seed_effort(store)
    _seed_milestone(store)
    return store


def test_restore_heading_levels_promotes_nested_markdown() -> None:
    assert restore_heading_levels(DEMOTED) == RESTORED
    extracted = extract_locked_input(f"## Goal\n\n{DEMOTED}\n## Exit criteria\n\nDone.\n")
    assert extracted == RESTORED


def test_dry_run_and_backed_up_import_preserve_versions(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    root = project.project_root
    _commit(root, PATH, V1, "approve v1")
    first = _seed_history(project, V1)
    _commit(root, PATH, V2, "rewrite")
    _commit(root, PATH, V3, "approve v3")
    second = compute_blueprint_contract_sha256(root, CONTRACT, [PATH])
    project.supersede(
        project.resolve("score:blueprint", "p1")["id"],
        payload={
            "phase": "p1",
            "effort": "alpha",
            "domain": "general",
            "requirements": ["R1"],
            "artifacts": [PATH],
            "contract_sha256": second,
            "template_version": 1,
        },
        body=_blueprint_body(),
    )
    before = project.change_token()
    dry = migrate_artifacts(project, apply=False)
    assert dry.ok
    assert not dry.applied
    assert project.change_token() == before
    assert {(item.contract_sha256, item.path, item.data) for item in dry.mappings} == {
        (first, PATH, V1),
        (second, PATH, V3),
    }

    refused = migrate_artifacts(project, apply=True)
    assert not refused.ok
    assert "missing backup" in refused.unresolved
    assert project.change_token() == before

    backup = open_backend(project.store_path).backup()
    report = migrate_artifacts(project, apply=True)
    assert report.ok and report.applied
    assert report.backup == backup
    assert report.planning_system_decisions
    decisions = project.get(report.planning_system_decisions, "score:artifact")
    assert decisions["subject"] == DECISIONS_SUBJECT
    digest = decisions["payload"]["digest"]
    assert isinstance(digest, str)
    assert project.read_content(digest) == RESTORED.encode()

    mappings = {
        (item["payload"]["contract_sha256"], item["payload"]["path"]): item
        for item in project.list("score:artifact-mapping")
    }
    first_id = mappings[(first, PATH)]["payload"]["artifact"]
    second_id = mappings[(second, PATH)]["payload"]["artifact"]
    assert isinstance(first_id, str) and isinstance(second_id, str)
    assert first_id != second_id
    assert project.read_content(content_digest(V1)) == V1
    assert project.read_content(content_digest(V3)) == V3

    historical = read_blueprint(
        next(
            record
            for record in project.list("score:blueprint")
            if record["payload"]["contract_sha256"] == first
        )
    )
    (root / PATH).unlink()
    loaded = load_verified_blueprint_artifacts(root, historical, project=project)
    assert loaded[0].text == V1.decode()

    token = project.change_token()
    repeated = migrate_artifacts(project, apply=True)
    assert repeated.ok
    assert repeated.planning_system_decisions == report.planning_system_decisions
    assert project.change_token() == token
    assert len(project.list("score:artifact-mapping")) == 2

    assert main(["plan", "migrate-artifacts", "--cwd", str(root), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["planning_system_decisions"] == report.planning_system_decisions
    assert PATH in payload["retirement_candidates"]
    assert (root / PATH).exists() is False


def test_history_selects_bytes_that_match_the_original_contract(project: Project) -> None:
    root = project.project_root
    _commit(root, PATH, V1, "approve v1")
    digest = _seed_history(project, V1)
    _commit(root, PATH, V2, "later rewrite")
    open_backend(project.store_path).backup()
    report = migrate_artifacts(project, apply=True)
    assert report.ok
    mapping = project.list("score:artifact-mapping")[0]
    assert mapping["payload"]["contract_sha256"] == digest
    artifact = project.get(str(mapping["payload"]["artifact"]), "score:artifact")
    stored = artifact["payload"]["digest"]
    assert isinstance(stored, str)
    assert project.read_content(stored) == V1
    (root / PATH).write_bytes(V2)
    blueprint = read_blueprint(project.resolve("score:blueprint", "p1"))
    loaded = load_verified_blueprint_artifacts(root, blueprint, project=project)
    assert loaded[0].text == V1.decode()


def test_missing_bytes_and_mismatch_write_nothing(project: Project) -> None:
    root = project.project_root
    create(
        project,
        "score:blueprint",
        "p1",
        {
            "phase": "p1",
            "effort": "alpha",
            "domain": "general",
            "requirements": ["R1"],
            "artifacts": [PATH],
            "contract_sha256": "sha256:" + "a" * 64,
            "template_version": 1,
        },
        body=_blueprint_body(),
    )
    open_backend(project.store_path).backup()
    before = project.change_token()
    missing = migrate_artifacts(project, apply=True)
    assert not missing.ok
    assert missing.missing_bytes
    assert project.change_token() == before

    _commit(root, PATH, V2, "unrelated bytes")
    mismatch = migrate_artifacts(project, apply=True)
    assert not mismatch.ok
    assert mismatch.mismatches
    assert project.change_token() == before
    assert project.list("score:artifact-mapping") == []


def test_damaged_mapped_pin_fails_even_with_a_local_copy(project: Project) -> None:
    root = project.project_root
    _commit(root, PATH, V1, "approve v1")
    _seed_history(project, V1)
    open_backend(project.store_path).backup()
    report = migrate_artifacts(project, apply=True)
    assert report.ok
    blueprint = read_blueprint(project.resolve("score:blueprint", "p1"))
    (root / PATH).write_bytes(V1)
    with closing(sqlite3.connect(project.store_path / "canon.db", isolation_level=None)) as db:
        db.execute("DELETE FROM content WHERE digest=?", (content_digest(V1),))
    with pytest.raises(ArtifactError, match="mapped artifact"):
        load_verified_blueprint_artifacts(root, blueprint, project=project)


def test_backup_restore_recovers_imported_pins(project: Project, tmp_path: Path) -> None:
    root = project.project_root
    _commit(root, PATH, V1, "approve v1")
    _seed_history(project, V1)
    backup = open_backend(project.store_path).backup()
    report = migrate_artifacts(project, apply=True)
    assert report.ok
    restored_root = tmp_path / "restored"
    shutil.copytree(root, restored_root, ignore=shutil.ignore_patterns("canon.db*", "backups"))
    shutil.copyfile(backup, restored_root / ".canon" / "canon.db")
    restored = open_store(restored_root, store=restored_root / ".canon")
    assert restored.list("score:artifact-mapping") == []
    open_backend(project.store_path).backup()
    again = migrate_artifacts(project, apply=True)
    assert again.planning_system_decisions == report.planning_system_decisions


def test_apply_without_planning_system_is_unresolved(tmp_path: Path) -> None:
    project = make_project(tmp_path / "repo")
    seed_effort(project)
    _commit(project.project_root, PATH, V1, "approve v1")
    _seed_history(project, V1)
    open_backend(project.store_path).backup()
    report = migrate_artifacts(project, apply=True)
    assert not report.ok
    assert any("planning-system" in item for item in report.unresolved)
    assert project.list("score:artifact") == []
