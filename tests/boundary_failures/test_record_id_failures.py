from __future__ import annotations

import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from orchestra.canon.backend import open_backend
from orchestra.canon.project import Project, open_store
from orchestra.canon.types import JsonObject, JsonValue, Record

SEEDS: dict[str, tuple[str, JsonObject]] = {
    "score:work-item": (
        "task-a",
        {"title": "a", "effort": "alpha", "phase": "p1", "kind": "repair", "assignee": ""},
    ),
    "score:standing-constraint": (
        "isolate-sdk",
        {"area": "payments", "rule": "Isolate the sdk.", "check": "true"},
    ),
    "tuner:finding": (
        "f1",
        {
            "claim": "c",
            "needs": "human",
            "basis": "b",
            "effort": "alpha",
            "invalidated_when": "x",
        },
    ),
    "conductor:landing": (
        "p1",
        {
            "phase": "p1",
            "effort": "alpha",
            "number": 1,
            "url": "https://example.com/1",
            "head_sha": "abc",
            "result": "success",
        },
    ),
    "composer:idea": ("idea", {"effort": "alpha", "status": "open", "kind": "deliver"}),
    "composer:area": ("area", {"title": "Area"}),
}

ROUTES = {
    "snapshot": "/api/snapshot",
    "hub": "/api/hub",
    "areas": "/api/areas",
    "product": "/api/product",
    "architecture": "/api/architecture",
    "phase": "/api/phase?effort=alpha&phase=p1",
    "task": "/api/task?id={work_item}",
    "record": "/api/record?id={damaged}",
    "backlog": "/api/backlog?effort=alpha&id={idea}",
}


@pytest.fixture(scope="session")
def record_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("record-template")
    built = make_project(root)
    seed_effort(built)
    built.update(built.resolve("score:phase", "p1")["id"], transition="in_progress")
    for record_type, (subject, payload) in SEEDS.items():
        create(built, record_type, subject, payload)
    return root


@pytest.fixture()
def project(record_template: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    return open_store(shutil.copytree(record_template, tmp_path / "repo", symlinks=True))


def _seeded(project: Project, record_type: str) -> Record:
    (record,) = project.list(record_type)
    return record


def _assert_damage_is_named(
    project: Project, route: str, record_type: str, field: str, value: JsonValue
) -> None:
    record = _seeded(project, record_type)
    path = ROUTES[route].format(
        damaged=record["id"],
        work_item=_seeded(project, "score:work-item")["id"],
        idea=_seeded(project, "composer:idea")["id"],
    )
    client = TestClient(create_app(project), raise_server_exceptions=False)
    before = client.get(path)
    assert before.status_code == 200, before.text

    changed: Record = {**record}
    changed[field] = value
    open_backend(project.store_path).write_record(changed, expected_revision=record["revision"])

    response = client.get(path)
    assert 500 <= response.status_code < 600, response.text
    assert record["id"] in response.text, response.text
    assert record["id"] in response.json()["error"]


def _assert_payload_field_is_named(
    project: Project, route: str, record_type: str, key: str, value: JsonValue
) -> None:
    payload = {**_seeded(project, record_type)["payload"], key: value}
    _assert_damage_is_named(project, route, record_type, "payload", payload)


@pytest.mark.parametrize("claim", [5, ["x"], {"a": 1}], ids=["number", "list", "object"])
def test_a_finding_claim_that_is_not_text_is_named(project: Project, claim: JsonValue) -> None:
    _assert_payload_field_is_named(project, "snapshot", "tuner:finding", "claim", claim)


@pytest.mark.parametrize("route", ["snapshot", "hub", "backlog"])
@pytest.mark.parametrize("phase", [["p1"], {"a": 1}], ids=["list", "object"])
def test_an_effort_goal_that_is_not_text_is_named(
    project: Project, route: str, phase: JsonValue
) -> None:
    _assert_payload_field_is_named(project, route, "score:effort", "goal", phase)


@pytest.mark.parametrize(
    ("record_type", "key", "value"),
    [
        pytest.param("tuner:finding", "claim", ["x"], id="finding-claim"),
        pytest.param("tuner:finding", "claim", {"a": 1}, id="finding-claim-object"),
        pytest.param("score:phase", "title", ["Phase one"], id="phase-title"),
        pytest.param("score:effort", "goal", ["g"], id="effort-goal"),
        pytest.param("composer:idea", "kind", ["deliver"], id="idea-kind"),
    ],
)
def test_a_needs_you_source_field_of_the_wrong_type_is_named(
    project: Project, record_type: str, key: str, value: JsonValue
) -> None:
    _assert_payload_field_is_named(project, "snapshot", record_type, key, value)


@pytest.mark.parametrize("route", list(ROUTES))
def test_every_route_names_a_phase_whose_payload_is_not_an_object(
    project: Project, route: str
) -> None:
    _assert_damage_is_named(project, route, "score:phase", "payload", ["x"])


@pytest.mark.parametrize("payload", ["x", 5, None], ids=["text", "number", "null"])
def test_the_record_route_names_a_payload_that_is_not_an_object(
    project: Project, payload: JsonValue
) -> None:
    _assert_damage_is_named(project, "record", "score:standing-constraint", "payload", payload)


@pytest.mark.parametrize("route", list(ROUTES))
def test_every_route_names_a_record_whose_relationships_are_not_an_object(
    project: Project, route: str
) -> None:
    _assert_damage_is_named(project, route, "score:standing-constraint", "relationships", ["x"])


@pytest.mark.parametrize(
    "relationships",
    ["x", 5, {"supersedes": 5}, {"supersedes": "rec-x"}, {"corrects": [["x"]]}],
    ids=["text", "number", "target-number", "target-text", "target-nested"],
)
def test_a_relationships_value_of_the_wrong_type_is_named(
    project: Project, relationships: JsonValue
) -> None:
    _assert_damage_is_named(
        project, "snapshot", "score:standing-constraint", "relationships", relationships
    )


@pytest.mark.parametrize(
    ("record_type", "route"),
    [
        ("score:effort", "snapshot"),
        ("score:effort", "backlog"),
        ("score:phase", "hub"),
        ("score:phase", "phase"),
        ("score:work-item", "task"),
        ("score:standing-constraint", "record"),
        ("composer:area", "areas"),
        ("tuner:finding", "hub"),
        ("conductor:landing", "snapshot"),
    ],
)
def test_a_subject_that_is_not_text_is_named(
    project: Project, record_type: str, route: str
) -> None:
    _assert_damage_is_named(project, route, record_type, "subject", 5)


@pytest.mark.parametrize(
    ("stored", "cause"),
    [
        ("json_set(record_json, '$.body', 'tampered')", "revision tamper detected"),
        ("'not json'", "Expecting value"),
    ],
    ids=["revision-tamper", "non-json"],
)
def test_a_corrupt_stored_row_returns_the_cause(project: Project, stored: str, cause: str) -> None:
    record = _seeded(project, "score:standing-constraint")
    with closing(sqlite3.connect(project.store_path / "canon.db")) as connection, connection:
        connection.execute(
            f"UPDATE records SET record_json={stored} WHERE record_id=?", (record["id"],)
        )

    client = TestClient(create_app(project), raise_server_exceptions=False)
    for path in ("/api/snapshot", ROUTES["record"].format(damaged=record["id"])):
        response = client.get(path)
        assert response.status_code == 500, response.text
        assert cause in response.json()["error"]


def test_phase_route_names_a_non_text_effort(project: Project) -> None:
    record = _seeded(project, "score:phase")
    client = TestClient(create_app(project), raise_server_exceptions=False)
    path = ROUTES["phase"]
    assert client.get(path).status_code == 200

    changed: Record = {**record}
    changed["payload"] = {**record["payload"], "effort": ["alpha"]}
    open_backend(project.store_path).write_record(changed, expected_revision=record["revision"])

    response = client.get(path)
    assert response.status_code == 500, response.text
    error = response.json()["error"]
    assert record["id"] in error
    assert "effort" in error
    assert client.get("/api/phase?effort=alpha&phase=missing").status_code == 404
