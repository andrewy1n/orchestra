from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from orchestra.canon.backend import open_backend
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, JsonValue, Record

SEEDS: dict[str, tuple[str, JsonObject]] = {
    "score:work-item": (
        "task-a",
        {"title": "a", "effort": "alpha", "phase": "p1", "kind": "repair", "assignee": ""},
    ),
    "score:specification": (
        "p1",
        {"phase": "p1", "effort": "alpha", "weight": "full", "requirements": ["R1"]},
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
    "score:continuity-question": ("alpha", {"owner": "user", "blocking": True, "scope": "plan"}),
    "conductor:assessment": (
        "p1-r1",
        {
            "phase": "p1",
            "effort": "alpha",
            "requirement": "R1",
            "status": "blocked",
            "next": "design",
            "level": "design",
            "confidence": "low",
        },
    ),
    "conductor:integration-report": (
        "p1",
        {"phase": "p1", "effort": "alpha", "result": "fail", "revision": "abc"},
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
    "journal": "/api/journal?effort=alpha",
    "record": "/api/record?id={damaged}",
    "requirement": "/api/requirement?effort=alpha&phase=p1&id=R1",
    "needs": "/api/needs?effort=alpha&id={finding}",
    "backlog": "/api/backlog?effort=alpha&id={idea}",
}


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    built = make_project(tmp_path / "repo")
    seed_effort(built)
    built.update(built.resolve("score:phase", "p1")["id"], transition="in_progress")
    for record_type, (subject, payload) in SEEDS.items():
        create(built, record_type, subject, payload)
    return built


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
        finding=_seeded(project, "tuner:finding")["id"],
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


@pytest.mark.parametrize("route", ["snapshot", "needs"])
@pytest.mark.parametrize("claim", [5, ["x"], {"a": 1}], ids=["number", "list", "object"])
def test_a_finding_claim_that_is_not_text_is_named(
    project: Project, route: str, claim: JsonValue
) -> None:
    _assert_payload_field_is_named(project, route, "tuner:finding", "claim", claim)


@pytest.mark.parametrize("route", ["snapshot", "hub", "needs", "backlog"])
@pytest.mark.parametrize("phase", [["p1"], {"a": 1}], ids=["list", "object"])
def test_a_specification_phase_that_is_not_scalar_is_named(
    project: Project, route: str, phase: JsonValue
) -> None:
    _assert_payload_field_is_named(project, route, "score:specification", "phase", phase)


@pytest.mark.parametrize(
    ("record_type", "key", "value"),
    [
        pytest.param("conductor:assessment", "phase", ["p1"], id="assessment-phase"),
        pytest.param("conductor:assessment", "requirement", ["R1"], id="assessment-requirement"),
        pytest.param("conductor:assessment", "next", ["design"], id="assessment-next"),
        pytest.param("conductor:integration-report", "phase", ["p1"], id="integration-phase"),
        pytest.param("score:continuity-question", "scope", 5, id="question-scope"),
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
    _assert_damage_is_named(project, "record", "score:position", "payload", payload)


@pytest.mark.parametrize("route", list(ROUTES))
def test_every_route_names_a_record_whose_relationships_are_not_an_object(
    project: Project, route: str
) -> None:
    _assert_damage_is_named(project, route, "score:position", "relationships", ["x"])


@pytest.mark.parametrize(
    "relationships",
    ["x", 5, {"supersedes": 5}, {"supersedes": "rec-x"}, {"corrects": [["x"]]}],
    ids=["text", "number", "target-number", "target-text", "target-nested"],
)
def test_a_relationships_value_of_the_wrong_type_is_named(
    project: Project, relationships: JsonValue
) -> None:
    _assert_damage_is_named(project, "snapshot", "score:position", "relationships", relationships)


@pytest.mark.parametrize(
    ("record_type", "route"),
    [
        ("score:effort", "snapshot"),
        ("score:effort", "needs"),
        ("score:effort", "backlog"),
        ("score:phase", "hub"),
        ("score:phase", "phase"),
        ("score:work-item", "task"),
        ("score:position", "record"),
        ("composer:area", "areas"),
        ("tuner:finding", "journal"),
        ("conductor:assessment", "snapshot"),
    ],
)
def test_a_subject_that_is_not_text_is_named(
    project: Project, record_type: str, route: str
) -> None:
    _assert_damage_is_named(project, route, record_type, "subject", 5)


@pytest.mark.parametrize(
    "stored",
    ["json_set(record_json, '$.body', 'tampered')", "'not json'"],
    ids=["revision-tamper", "non-json"],
)
def test_a_corrupt_stored_row_stays_not_found(project: Project, stored: str) -> None:
    record = _seeded(project, "score:position")
    with closing(sqlite3.connect(project.store_path / "canon.db")) as connection, connection:
        connection.execute(
            f"UPDATE records SET record_json={stored} WHERE record_id=?", (record["id"],)
        )

    response = TestClient(create_app(project), raise_server_exceptions=False).get("/api/snapshot")

    assert response.status_code == 404, response.text
