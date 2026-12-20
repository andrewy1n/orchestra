from __future__ import annotations

import json
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort, use_legacy_planning_schema

from orchestra.canon.backend import open_backend
from orchestra.canon.errors import StaleWriteError, StoreError
from orchestra.canon.metadata import MetadataFiles
from orchestra.canon.modules import discover
from orchestra.canon.types import JsonObject, Record, get_object
from orchestra.canon.validation import TransitionError, ValidationError
from orchestra.cli import main
from orchestra.score.planning.template_cutover import migrate_template_v1
from orchestra.score.planning.templates import blueprint_scaffold


@pytest.mark.parametrize("version", ["2.9.0", "2.10.0"])
def test_cutover_preserves_plans_and_history(tmp_path: Path, version: str) -> None:
    project = make_project(tmp_path / "repo")
    seed_effort(project)
    backend = open_backend(project.store_path)
    current = backend.read_snapshot("score")
    assert current is not None
    use_legacy_planning_schema(project, version)

    body = blueprint_scaffold(version=1)
    digest = "sha256:" + "a" * 64
    first = project.create(
        record_type="score:blueprint",
        subject="p1",
        payload={
            "phase": "p1",
            "effort": "alpha",
            "domain": "general",
            "requirements": ["R1"],
            "contract_sha256": digest,
            "artifacts": ["docs/plan.md"],
        },
        body=body,
    )
    active = project.supersede(first["id"], body=body.replace("<path>", "src/main.py"))["record"]
    seed_effort(project, effort="beta", phase="p2")
    versioned_payload = {**first["payload"], "phase": "p2", "effort": "beta"}
    if version == "2.10.0":
        versioned_payload["template_version"] = 1
    versioned = project.create(
        record_type="score:blueprint",
        subject="p2",
        payload=versioned_payload,
        body=body,
    )
    history = project.get(first["id"])
    first_chain = project.history(first["id"])
    active_chain = project.history(active["id"])
    old_body = "## Outcome\n\nShip the Outcome.\n\n## Exit criteria\n\nMeet it.\n"
    milestones: list[Record] = []
    for ordinal, state in enumerate(("planned", "in_progress", "done", "withdrawn"), 1):
        record = project.create(
            record_type="score:milestone",
            subject=state,
            payload={"effort": "alpha", "ordinal": ordinal, "title": state},
            body=old_body,
        )
        if state in {"in_progress", "done"}:
            record = project.update(record["id"], transition="in_progress")
        if state in {"done", "withdrawn"}:
            record = project.update(record["id"], transition=state)
        milestones.append(record)
    assert project.validate() == []

    before = project.change_token()
    with pytest.raises(StaleWriteError, match="score schema changed since the snapshot"):
        project.apply_at_snapshot([], before, schema_upgrade=("2.8.0", discover()["score"]))
    with pytest.raises(ValidationError, match="missing required section 'Goal'"):
        project.apply_at_snapshot(
            [
                {
                    "op": "supersede",
                    "id": active["id"],
                    "expected_revision": active["revision"],
                    "payload": {"template_version": 1},
                },
            ],
            before,
            schema_upgrade=(version, discover()["score"]),
        )
    assert project.change_token() == before
    assert project.schemas().versions["score"] == version
    assert project.validate() == []

    assert migrate_template_v1(project) == 6
    assert project.validate() == []
    assert backend.read_snapshot("score") == current
    with pytest.raises(ValidationError, match="template_version"):
        project.create(
            record_type="score:blueprint",
            subject="missing-version",
            payload=active["payload"],
            body=body,
        )
    with pytest.raises(ValidationError, match="Goal"):
        project.create(
            record_type="score:milestone",
            subject="missing-goal",
            payload=milestones[0]["payload"],
            body=old_body,
        )
    new_blueprint = project.resolve("score:blueprint", "p1")
    assert new_blueprint.get("body") == active.get("body")
    assert new_blueprint["payload"] == {**active["payload"], "template_version": 1}
    assert new_blueprint["relationships"] == {"supersedes": [active["id"]]}
    new_versioned = project.resolve("score:blueprint", "p2")
    assert new_versioned["payload"] == {**versioned["payload"], "template_version": 1}
    assert new_versioned["relationships"] == {"supersedes": [versioned["id"]]}
    with pytest.raises(ValidationError, match="changes nothing"):
        project.supersede(new_versioned["id"], expected_revision=new_versioned["revision"])
    assert project.get(first["id"]) == history
    assert project.history(first["id"]) == first_chain
    assert project.history(active["id"])[:-1] == active_chain
    for old in [active, versioned, *milestones]:
        prior = project.get(old["id"])
        assert prior["lifecycle_state"] == "superseded"
        assert prior.get("body") == old.get("body")
        assert prior["payload"] == old["payload"]
    for old in milestones:
        updated = project.resolve("score:milestone", old["subject"])
        assert updated.get("body") == old_body.replace("## Outcome", "## Goal")
        assert updated["payload"] == old["payload"]
        assert updated["lifecycle_state"] == old["lifecycle_state"]
        assert updated["relationships"] == {"supersedes": [old["id"]]}
    migrated = project.change_token()
    assert migrate_template_v1(project) == 0
    assert project.change_token() == migrated


def test_cutover_restores_records_and_metadata_on_config_write_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = make_project(tmp_path / "repo")
    seed_effort(project)
    use_legacy_planning_schema(project)
    milestone = project.create(
        record_type="score:milestone",
        subject="ship",
        payload={"effort": "alpha", "ordinal": 1, "title": "Ship"},
        body="## Outcome\n\nShip.\n\n## Exit criteria\n\nMeet it.\n",
    )
    before = project.change_token()
    backend = open_backend(project.store_path)
    old_config = backend.load_config()
    old_snapshot = backend.read_snapshot("score")
    write_config = MetadataFiles.write_config

    def fail_new_config(metadata: MetadataFiles, config: JsonObject) -> None:
        if config != old_config:
            raise OSError("cannot write upgraded config")
        write_config(metadata, config)

    with monkeypatch.context() as patch:
        patch.setattr(MetadataFiles, "write_config", fail_new_config)
        with pytest.raises(OSError, match="cannot write upgraded config"):
            migrate_template_v1(project)

    assert project.change_token() == before
    assert project.resolve("score:milestone", "ship") == milestone
    assert backend.read_snapshot("score") == old_snapshot
    assert backend.load_config() == old_config
    assert project.validate() == []
    assert migrate_template_v1(project) == 1
    assert project.validate() == []


def test_cutover_leaves_converted_score_2_11_store_unchanged(tmp_path: Path) -> None:
    project = make_project(tmp_path / "repo")
    seed_effort(project)
    backend = open_backend(project.store_path)
    schema = project.schemas().modules["score"]
    config = backend.load_config()
    versions = get_object(config, "schemas")
    assert versions is not None
    schema["version"] = versions["score"] = "2.11.0"
    snapshot = json.dumps(schema)
    backend.write_snapshot("score", snapshot)
    backend.write_config(config)
    project.create(
        record_type="score:milestone",
        subject="ship",
        payload={"effort": "alpha", "ordinal": 1, "title": "Ship"},
        body="## Goal\n\nShip.\n\n## Exit criteria\n\nMeet it.\n",
    )
    project.create(
        record_type="score:blueprint",
        subject="p1",
        payload={
            "phase": "p1",
            "effort": "alpha",
            "domain": "general",
            "requirements": ["R1"],
            "contract_sha256": "sha256:" + "a" * 64,
            "artifacts": ["docs/plan.md"],
            "template_version": 1,
        },
        body=blueprint_scaffold(version=1),
    )
    records = project.records()
    token = project.change_token()

    assert migrate_template_v1(project) == 0
    assert project.records() == records
    assert project.change_token() == token
    assert backend.read_snapshot("score") == snapshot
    assert backend.load_config() == config


def test_cutover_command_refuses_unsupported_store_schema(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make_project(tmp_path / "repo")
    use_legacy_planning_schema(project, "2.8.0")
    before = project.change_token()
    root = str(project.project_root)
    assert main(["plan", "migrate-template-v1", "--cwd", root, "--store", root]) == 2
    assert "template cutover requires Score" in capsys.readouterr().err
    assert project.change_token() == before


@pytest.mark.parametrize("state", ["done", "withdrawn"])
def test_milestone_supersede_obeys_lifecycle_outside_migration(tmp_path: Path, state: str) -> None:
    project = make_project(tmp_path / "repo")
    seed_effort(project)
    milestone = project.create(
        record_type="score:milestone",
        subject="ship",
        payload={"effort": "alpha", "ordinal": 1, "title": "Ship"},
        body="## Goal\n\nShip.\n\n## Exit criteria\n\nMeet it.\n",
    )
    if state == "done":
        milestone = project.update(milestone["id"], transition="in_progress")
    milestone = project.update(milestone["id"], transition=state)
    with pytest.raises(TransitionError, match="invalid transition"):
        project.supersede(milestone["id"], payload={"title": "Updated"}, transition=state)
    assert project.resolve("score:milestone", "ship") == milestone


@pytest.mark.parametrize("extra_heading", ["Outcome", "Goal"])
def test_cutover_rejects_ambiguous_milestone_body(tmp_path: Path, extra_heading: str) -> None:
    project = make_project(tmp_path / "repo")
    seed_effort(project)
    use_legacy_planning_schema(project)
    milestone = project.create(
        record_type="score:milestone",
        subject="ship",
        payload={"effort": "alpha", "ordinal": 1, "title": "Ship"},
        body=f"## Outcome\n\nShip.\n\n## {extra_heading}\n\nExtra.\n\n## Exit criteria\n\nMeet it.\n",
    )
    before = project.change_token()
    with pytest.raises(StoreError, match=r"ship.*exactly one ## Outcome"):
        migrate_template_v1(project)
    assert project.change_token() == before
    assert project.resolve("score:milestone", "ship") == milestone


def test_cutover_works_after_updated_schema_files_have_been_checked_out(tmp_path: Path) -> None:
    project = make_project(tmp_path / "repo")
    seed_effort(project)
    backend = open_backend(project.store_path)
    current_snapshot = backend.read_snapshot("score")
    current_config = backend.load_config()
    assert current_snapshot is not None
    use_legacy_planning_schema(project)
    milestone = project.create(
        record_type="score:milestone",
        subject="ship",
        payload={"effort": "alpha", "ordinal": 1, "title": "Ship"},
        body="## Outcome\n\nShip.\n\n## Exit criteria\n\nMeet it.\n",
    )
    project.update(milestone["id"], transition="withdrawn")
    backend.write_snapshot("score", current_snapshot)
    backend.write_config(current_config)

    assert migrate_template_v1(project) == 1
    updated = project.resolve("score:milestone", "ship")
    assert updated["lifecycle_state"] == "withdrawn"
    assert updated.get("body", "").startswith("## Goal\n")
    assert project.validate() == []
