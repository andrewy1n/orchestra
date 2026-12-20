from __future__ import annotations

import base64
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
from orchestra.canon.types import JsonObject, get_object
from orchestra.cli import main
from orchestra.conductor.landing.land import detect_contract_deviations
from orchestra.score.planning.artifact_migration import (
    DECISIONS_SUBJECT,
    MigrationError,
    extract_locked_input,
    mapping_subject,
    migrate_artifacts,
    restore_heading_levels,
)
from orchestra.score.planning.artifact_records import publish
from orchestra.score.planning.artifacts import (
    ArtifactError,
    compute_blueprint_contract_sha256,
    load_verified_blueprint_artifacts,
    render_pinned_artifacts,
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
    assert extract_locked_input(f"## Goal\n\n{RESTORED}\n## Exit criteria\n\nDone.\n") == RESTORED


def test_extract_only_the_revised_design_and_preserve_fenced_examples() -> None:
    fenced = "```markdown\n## Goal\n# Heading inside example\n```\n"
    excerpt = extract_locked_input(
        f"## Goal\n\nMilestone summary.\n\n{DEMOTED}{fenced}\n"
        "### Implementation notes\n\nExclude this section.\n\n## Exit criteria\n\nDone."
    )
    assert excerpt == RESTORED + fenced
    with pytest.raises(MigrationError, match="Decisions title"):
        extract_locked_input("## Goal\n\nLegacy summary without locked input.")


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
    assert PATH in dry.tracked_paths
    assert dry.retirement_candidates == []
    assert {(item.contract_sha256, item.path, item.data) for item in dry.mappings} == {
        (first, PATH, V1),
        (second, PATH, V3),
    }

    backups = project.store_path / "backups"
    backups.mkdir()
    unreadable = backups / "not-a-backup.db"
    unreadable.write_bytes(b"unrelated file")
    with pytest.raises(MigrationError, match="cannot read backup"):
        migrate_artifacts(project, apply=True)
    unreadable.unlink()
    unrelated = make_project(root.parent / "unrelated")
    unrelated_backup = open_backend(unrelated.store_path).backup()
    shutil.copyfile(unrelated_backup, backups / "unrelated-store.db")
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
    loaded = load_verified_blueprint_artifacts(root, historical)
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
    assert report.retirement_candidates == []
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


def test_retry_reports_current_decisions_id_when_an_older_revision_has_the_same_bytes(
    project: Project,
) -> None:
    path = Path("planning-system-decisions.md")
    open_backend(project.store_path).backup()
    original = migrate_artifacts(project, apply=True).planning_system_decisions
    assert original is not None
    changed = publish(project, DECISIONS_SUBJECT, path, V2, supersedes=original)
    current = publish(project, DECISIONS_SUBJECT, path, RESTORED.encode(), supersedes=changed["id"])
    before = project.change_token()

    report = migrate_artifacts(project, apply=True)

    assert report.ok and report.applied
    assert report.planning_system_decisions == current["id"]
    assert project.change_token() == before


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


def _blueprint_payload(digest: str) -> JsonObject:
    return {
        "phase": "p1",
        "effort": "alpha",
        "domain": "general",
        "requirements": ["R1"],
        "artifacts": [PATH],
        "contract_sha256": digest,
        "template_version": 1,
    }


def _superseded_draft(project: Project) -> tuple[str, str]:
    """A draft whose bytes were edited before they were committed, then replaced."""
    draft = create(
        project,
        "score:blueprint",
        "p1",
        _blueprint_payload("sha256:" + "a" * 64),
        body=_blueprint_body(),
    )
    _commit(project.project_root, PATH, V1, "final bytes")
    digest = compute_blueprint_contract_sha256(project.project_root, CONTRACT, [PATH])
    successor = project.supersede(
        draft["id"], payload=_blueprint_payload(digest), body=_blueprint_body()
    )
    return draft["id"], successor["record"]["id"]


def test_unrecoverable_superseded_draft_blocks_until_explicitly_accepted(
    project: Project,
) -> None:
    draft, _successor = _superseded_draft(project)
    open_backend(project.store_path).backup()

    blocked = migrate_artifacts(project, apply=True)
    assert not blocked.ok
    assert [row.split()[0] for row in blocked.mismatches] == [draft]
    assert project.list("score:artifact-mapping") == []

    accepted = migrate_artifacts(project, apply=True, accepted=frozenset({draft}))
    assert accepted.ok and accepted.applied
    assert [row.split()[0] for row in accepted.accepted_unrecoverable] == [draft]
    assert accepted.as_json()["accepted_unrecoverable"] == accepted.accepted_unrecoverable
    mappings = project.list("score:artifact-mapping")
    assert len(mappings) == 1
    assert mappings[0]["subject"] == mapping_subject(
        compute_blueprint_contract_sha256(project.project_root, CONTRACT, [PATH]), PATH
    )


def test_acceptance_is_refused_for_a_draft_that_other_records_reference(
    project: Project,
) -> None:
    draft, _successor = _superseded_draft(project)
    create(
        project,
        "score:phase",
        "p2",
        {"title": "p2", "ordinal": 2, "effort": "alpha"},
        body=f"## Problem\n\nBuilt on {draft}.\n\n## Approach\n\nReuse it.\n\n## Exit criteria\n\nDone.\n",
    )

    report = migrate_artifacts(project, apply=False, accepted=frozenset({draft}))

    assert not report.ok
    assert report.accepted_unrecoverable == []
    assert any(
        "cannot accept as unrecoverable: is referenced by" in row for row in report.unresolved
    )


def test_acceptance_is_refused_for_an_active_blueprint(project: Project) -> None:
    active = create(
        project,
        "score:blueprint",
        "p1",
        _blueprint_payload("sha256:" + "a" * 64),
        body=_blueprint_body(),
    )

    report = migrate_artifacts(project, apply=False, accepted=frozenset({active["id"]}))

    assert not report.ok
    assert any("is active, not superseded" in row for row in report.unresolved)


def test_acceptance_is_refused_when_the_bytes_resolve_or_the_id_is_unknown(
    project: Project,
) -> None:
    draft, successor = _superseded_draft(project)

    report = migrate_artifacts(
        project, apply=False, accepted=frozenset({draft, successor, "rec-unknown"})
    )

    refused = [row.split(":")[0] for row in report.unresolved]
    assert sorted(refused) == sorted([successor, "rec-unknown"])
    assert [row.split()[0] for row in report.accepted_unrecoverable] == [draft]


def test_recovers_approved_bytes_only_in_git_index(project: Project) -> None:
    root = project.project_root
    path = root / PATH
    path.parent.mkdir(parents=True)
    path.write_bytes(V1)
    _git(root, "add", PATH)
    _seed_history(project)
    path.write_bytes(V2)
    open_backend(project.store_path).backup()

    report = migrate_artifacts(project, apply=True)
    assert report.ok and report.applied
    assert report.retirement_candidates == []
    assert path.read_bytes() == V2
    path.unlink()
    blueprint = read_blueprint(project.resolve("score:blueprint", "p1"))
    assert load_verified_blueprint_artifacts(root, blueprint)[0].text == V1.decode()


def test_ambiguous_history_stops_before_publication(project: Project) -> None:
    root = project.project_root
    paths = [f"docs/plans/input-{index}.md" for index in range(13)]
    for path in paths:
        candidate = root / path
        candidate.parent.mkdir(parents=True, exist_ok=True)
        candidate.write_bytes(V1)
    _git(root, "add", *paths)
    _git(root, "commit", "-qm", "first versions")
    digest = compute_blueprint_contract_sha256(root, CONTRACT, paths)
    create(
        project,
        "score:blueprint",
        "p1",
        {
            "phase": "p1",
            "effort": "alpha",
            "domain": "general",
            "requirements": ["R1"],
            "artifacts": paths,
            "contract_sha256": digest,
            "template_version": 1,
        },
        body=_blueprint_body(),
    )
    for path in paths:
        (root / path).write_bytes(V2)
    _git(root, "add", *paths)
    _git(root, "commit", "-qm", "second versions")
    open_backend(project.store_path).backup()
    before = project.change_token()
    report = migrate_artifacts(project, apply=True)
    assert any("ambiguous history" in entry for entry in report.unresolved)
    assert project.change_token() == before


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
        load_verified_blueprint_artifacts(root, blueprint)
    with pytest.raises(ValueError, match="mapped artifact"):
        detect_contract_deviations(root, project.records(), "p1", (), project=project)
    report = migrate_artifacts(project, apply=True)
    assert report.conflicts
    assert not report.applied
    assert report.retirement_candidates == []


def test_inventory_reports_unsupported_verified_pin_before_apply(project: Project) -> None:
    root = project.project_root
    unsupported = ".orchestra/artifacts/p1/notes.xyz"
    _commit(root, unsupported, V1, "approve unsupported path")
    _seed_history(project, path=unsupported)
    open_backend(project.store_path).backup()
    before = project.change_token()

    dry_run = migrate_artifacts(project, apply=False)
    assert not dry_run.ok
    assert any(
        unsupported in error and "unsupported artifact format" in error
        for error in dry_run.unresolved
    )
    applied = migrate_artifacts(project, apply=True)
    assert not applied.applied
    assert applied.unresolved == dry_run.unresolved
    assert project.list("score:artifact") == []
    assert project.change_token() == before


def test_dry_run_reads_version_four_store_without_upgrading(project: Project) -> None:
    root = project.project_root
    _commit(root, PATH, V1, "approve legacy path")
    _seed_history(project)
    open_backend(project.store_path).backup()
    with closing(sqlite3.connect(project.store_path / "canon.db", isolation_level=None)) as db:
        db.execute("UPDATE meta SET value='4' WHERE key='record_refs_schema'")
        report = migrate_artifacts(project, apply=False)
        assert report.ok
        assert [item.path for item in report.mappings] == [PATH]
        assert db.execute("SELECT value FROM meta WHERE key='record_refs_schema'").fetchone() == (
            "4",
        )
    applied = migrate_artifacts(project, apply=True)
    assert applied.applied and applied.ok


def test_invalid_store_binding_fails_even_with_a_local_copy(project: Project) -> None:
    root = project.project_root
    _commit(root, PATH, V1, "approve v1")
    _seed_history(project)
    blueprint = read_blueprint(project.resolve("score:blueprint", "p1"))
    (root / ".canon" / "store-binding.local.json").write_text("{}", encoding="utf-8")

    with pytest.raises(ArtifactError, match="Invalid store binding"):
        load_verified_blueprint_artifacts(root, blueprint)


def test_duplicate_mapping_is_reported_before_writing(project: Project) -> None:
    root = project.project_root
    _commit(root, PATH, V1, "approve v1")
    contract = _seed_history(project)
    open_backend(project.store_path).backup()
    assert migrate_artifacts(project, apply=True).ok
    mapping = project.resolve("score:artifact-mapping", mapping_subject(contract, PATH))
    create(project, "score:artifact-mapping", "duplicate", mapping["payload"])
    before = project.change_token()
    report = migrate_artifacts(project, apply=True)
    assert report.conflicts
    assert report.retirement_candidates == []
    assert project.change_token() == before


def test_retry_uses_verified_partial_mapping_without_its_checkout_bytes(project: Project) -> None:
    root = project.project_root
    other = "docs/plans/other.md"
    for name, data in [(PATH, V1), (other, V2)]:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    contract = compute_blueprint_contract_sha256(root, CONTRACT, [PATH, other])
    create(
        project,
        "score:blueprint",
        "p1",
        {
            "phase": "p1",
            "effort": "alpha",
            "domain": "general",
            "requirements": ["R1"],
            "artifacts": [PATH, other],
            "contract_sha256": contract,
            "template_version": 1,
        },
        body=_blueprint_body(),
    )
    revision = publish(project, "legacy-test", Path(PATH), V1)
    create(
        project,
        "score:artifact-mapping",
        mapping_subject(contract, PATH),
        {"contract_sha256": contract, "path": PATH, "artifact": revision["id"]},
    )
    open_backend(project.store_path).backup()
    (root / PATH).unlink()
    report = migrate_artifacts(project, apply=True)
    assert report.ok and report.applied
    (root / other).unlink()
    blueprint = read_blueprint(project.resolve("score:blueprint", "p1"))
    assert [item.text for item in load_verified_blueprint_artifacts(root, blueprint)] == [
        V1.decode(),
        V2.decode(),
    ]


def test_backup_restore_recovers_imported_pins(project: Project, tmp_path: Path) -> None:
    root = project.project_root
    _commit(root, PATH, V1, "approve v1")
    _seed_history(project, V1)
    backend = open_backend(project.store_path)
    schema = project.schemas().modules["score"]
    config = backend.load_config()
    types = get_object(schema, "types")
    versions = get_object(config, "schemas")
    assert types is not None and versions is not None
    del types["artifact"]
    del types["artifact-mapping"]
    schema["version"] = versions["score"] = "2.13.0"
    backend.write_snapshot("score", json.dumps(schema))
    backend.write_config(config)
    backup = backend.backup()
    restored_root = tmp_path / "restored"
    shutil.copytree(root, restored_root, ignore=shutil.ignore_patterns("canon.db*", "backups"))
    shutil.copyfile(backup, restored_root / ".canon" / "canon.db")
    restored = open_store(restored_root, store=restored_root / ".canon")
    assert "score:artifact-mapping" not in restored.schemas().types
    report = migrate_artifacts(project, apply=True)
    assert report.ok
    assert "score:artifact-mapping" in project.schemas().types
    imported_backup = open_backend(project.store_path).backup()
    imported_root = tmp_path / "restored-import"
    shutil.copytree(root, imported_root, ignore=shutil.ignore_patterns("canon.db*", "backups"))
    shutil.copyfile(imported_backup, imported_root / ".canon" / "canon.db")
    restored = open_store(imported_root, store=imported_root / ".canon")
    (imported_root / PATH).unlink()
    blueprint = read_blueprint(restored.resolve("score:blueprint", "p1"))
    assert (
        load_verified_blueprint_artifacts(imported_root, blueprint, project=restored)[0].text
        == V1.decode()
    )
    again = migrate_artifacts(project, apply=True)
    assert again.planning_system_decisions == report.planning_system_decisions


def test_stale_same_store_backup_does_not_authorize_migration(project: Project) -> None:
    root = project.project_root
    _commit(root, PATH, V1, "approve v1")
    _seed_history(project, V1)
    open_backend(project.store_path).backup()
    project.create(
        record_type="score:effort",
        subject="beta",
        payload={"goal": "Later approval window", "kind": "deliver"},
    )
    before = project.change_token()
    report = migrate_artifacts(project, apply=True)
    assert not report.ok
    assert "missing backup" in report.unresolved
    assert project.change_token() == before
    assert project.list("score:artifact") == []


def test_mapped_binary_pin_keeps_its_revision_selector(project: Project) -> None:
    root = project.project_root
    path = ".orchestra/artifacts/p1/preview.png"
    png = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR42mNgYGAAAAAEAAHI6uv5AAAAAElFTkSuQmCC"
    )
    _commit(root, path, png, "approve preview")
    digest = compute_blueprint_contract_sha256(root, CONTRACT, [path])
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
    open_backend(project.store_path).backup()
    report = migrate_artifacts(project, apply=True)
    assert report.ok and report.applied
    mapping = next(
        item for item in project.list("score:artifact-mapping") if item["payload"]["path"] == path
    )
    revision_id = mapping["payload"]["artifact"]
    assert isinstance(revision_id, str)
    (root / path).unlink()
    blueprint = read_blueprint(project.resolve("score:blueprint", "p1"))
    loaded = load_verified_blueprint_artifacts(root, blueprint)
    assert loaded[0].revision_id == revision_id
    assert loaded[0].text is None
    rendered = render_pinned_artifacts(loaded)
    assert f"orchestra artifact export --id {revision_id}" in rendered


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
