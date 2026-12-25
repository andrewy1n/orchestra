from __future__ import annotations

import json

import pytest
from conftest import Cli

from orchestra.canon.backend import open_backend
from orchestra.canon.project import Project
from orchestra.canon.types import JsonValue, Record


def _damage(project: Project, record: Record, field: str, value: JsonValue) -> Record:
    changed: Record = {**record}
    changed[field] = value
    return open_backend(project.store_path).write_record(
        changed, expected_revision=record["revision"]
    )


@pytest.mark.parametrize("verb", ["update", "supersede"])
def test_command_repairs_a_non_object_payload(cli: Cli, project: Project, verb: str) -> None:
    original = project.create(
        record_type="alpha:task", subject="task", payload={"title": "Old", "owner": "ann"}
    )
    damaged = _damage(project, original, "payload", ["damaged"])
    backend = open_backend(project.store_path)
    history = project.history(original["id"])

    rejected = cli(verb, "--id", original["id"], "--payload", "{}")
    assert rejected.code == 4, rejected.out + rejected.err
    assert "title" in rejected.out + rejected.err
    assert project.get(original["id"]) == damaged
    assert project.history(original["id"]) == history
    assert project.list("alpha:task") == [damaged]

    payload = {"title": "Repaired"}
    accepted = cli(verb, "--id", original["id"], "--payload", json.dumps(payload))
    assert accepted.code == 0, accepted.out + accepted.err
    (current,) = [
        record for record in project.list("alpha:task") if record["lifecycle_state"] == "planned"
    ]
    assert current["payload"] == payload
    assert any(record == damaged for record in backend.read_history())
    assert project.validate() == []
