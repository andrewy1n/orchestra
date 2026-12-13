from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from enum import Enum

import pytest
from fastapi.testclient import TestClient
from httpx import Response

from dashboard.backend.server.app import create_app
from orchestra.canon.project import Project
from orchestra.canon.revision import compute_revision
from orchestra.canon.types import JsonObject, JsonValue, Record
from tests.boundary_failures import test_record_id_failures as seeded
from tests.boundary_failures import test_superseded_record_failures as replaced

record_template = seeded.record_template
project = seeded.project


class Absent(Enum):
    KEY = "key"


BROKEN_KEYS = [
    pytest.param("id", Absent.KEY, id="id-missing"),
    pytest.param("id", 5, id="id-number"),
    pytest.param("id", None, id="id-null"),
    pytest.param("record_type", Absent.KEY, id="record-type-missing"),
    pytest.param("record_type", 5, id="record-type-number"),
    pytest.param("lifecycle_state", Absent.KEY, id="lifecycle-state-missing"),
    pytest.param("recorded_at", Absent.KEY, id="recorded-at-missing"),
    pytest.param("recorded_at", "bogus", id="recorded-at-not-a-time"),
    pytest.param("recorded_at", "2026-01-01T00:00:00", id="recorded-at-without-zone"),
]

SKIPPED = [
    pytest.param(verb, *case.values, id=f"{verb}-{case.id}")
    for verb in ("supersede", "correct")
    for case in BROKEN_KEYS
    # Without its lifecycle_state a superseded record no longer says it is superseded.
    if not (verb == "supersede" and case.values[0] == "lifecycle_state")
]

REPLACEMENTS: dict[str, tuple[str, JsonObject]] = {
    "supersede": ("score:standing-constraint", {"rule": "later"}),
    "correct": ("conductor:landing", {"head_sha": "def"}),
}


def _only(project: Project, record_type: str) -> Record:
    (record,) = project.list(record_type)
    return record


def _get(project: Project, path: str) -> Response:
    return TestClient(create_app(project), raise_server_exceptions=False).get(path)


def _path(project: Project, route: str, record_id: str) -> str:
    return seeded.ROUTES[route].format(
        damaged=record_id,
        work_item=_only(project, "score:work-item")["id"],
        finding=_only(project, "tuner:finding")["id"],
        idea=_only(project, "composer:idea")["id"],
    )


def _store_below_validation(project: Project, row_id: str, record: dict[str, object]) -> None:
    revision = compute_revision(record)
    with closing(sqlite3.connect(project.store_path / "canon.db")) as connection, connection:
        connection.execute(
            "UPDATE records SET record_json=?, revision=? WHERE record_id=?",
            (json.dumps({**record, "revision": revision}), revision, row_id),
        )


def _damage(project: Project, record_id: str, key: str, value: JsonValue | Absent) -> None:
    record: dict[str, object] = {**project.get(record_id)}
    if isinstance(value, Absent):
        del record[key]
    else:
        record[key] = value
    _store_below_validation(project, record_id, record)


def _assert_named(response: Response, record_id: str) -> None:
    assert 500 <= response.status_code < 600, f"{response.status_code} {response.text[:300]}"
    assert response.headers["content-type"].startswith("application/json"), response.text
    assert record_id in response.json()["error"]


@pytest.mark.parametrize("route", list(seeded.ROUTES))
@pytest.mark.parametrize(("key", "value"), BROKEN_KEYS)
def test_every_route_names_a_live_record_with_a_broken_envelope_key(
    project: Project, route: str, key: str, value: JsonValue | Absent
) -> None:
    record_id = _only(project, "score:phase")["id"]
    path = _path(project, route, record_id)
    before = _get(project, path)
    assert before.status_code == 200, before.text

    _damage(project, record_id, key, value)

    _assert_named(_get(project, path), record_id)


@pytest.mark.parametrize(("verb", "key", "value"), SKIPPED)
def test_a_skipped_record_with_a_broken_envelope_key_stays_skipped(
    project: Project, verb: str, key: str, value: JsonValue | Absent
) -> None:
    record_type, payload = REPLACEMENTS[verb]
    predecessor = _only(project, record_type)
    successor = replaced._replace_with_canon(project, verb, predecessor, payload)

    _damage(project, predecessor["id"], key, value)

    assert replaced._failed_routes(project, successor) == {}
    response = _get(project, f"/api/record?id={predecessor['id']}")
    assert response.status_code == 404, f"{response.status_code} {response.text[:300]}"
    assert "not found" in response.json()["error"]
    assert predecessor["id"] in response.json()["error"]
