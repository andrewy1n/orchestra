from __future__ import annotations

import json
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort

from orchestra.canon.backend import open_backend
from orchestra.canon.modules import discover
from orchestra.canon.types import Record, get_object
from orchestra.canon.validation import ValidationError
from orchestra.score.planning.template_cutover import migrate_template_v1
from orchestra.score.planning.templates import blueprint_scaffold


def test_cutover_preserves_plans_and_history(tmp_path: Path) -> None:
    project = make_project(tmp_path / "repo")
    seed_effort(project)
    backend = open_backend(project.store_path)
    current = backend.read_snapshot("score")
    assert current is not None
    schemas = project.schemas()
    legacy = schemas.modules["score"]
    config = backend.load_config()
    versions = get_object(config, "schemas")
    types = get_object(legacy, "types")
    assert versions is not None and types is not None
    milestone = get_object(types, "milestone")
    blueprint = get_object(types, "blueprint")
    assert milestone is not None and blueprint is not None
    fields = get_object(blueprint, "fields")
    assert fields is not None
    milestone["sections"] = ["Outcome", "Exit criteria"]
    del milestone["superseded_section_aliases"]
    del milestone["supersede_preserve_state"]
    fields["template_version"] = {"type": "integer", "optional": True}
    legacy["version"] = versions["score"] = "2.10.0"
    backend.write_snapshot("score", json.dumps(legacy))
    backend.write_config(config)

    body = blueprint_scaffold()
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
    versioned = project.create(
        record_type="score:blueprint",
        subject="p2",
        payload={**first["payload"], "phase": "p2", "effort": "beta", "template_version": 1},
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
            schema_upgrade=("2.10.0", discover()["score"]),
        )
    assert project.change_token() == before
    assert project.schemas().versions["score"] == "2.10.0"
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
    assert new_versioned["payload"] == versioned["payload"]
    assert new_versioned["relationships"] == {"supersedes": [versioned["id"]]}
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
