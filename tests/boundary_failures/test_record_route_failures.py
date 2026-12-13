from __future__ import annotations

import json
import sqlite3
from contextlib import closing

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

TEXT_FIELD_DAMAGE = [
    pytest.param("body", 5, id="body-number"),
    pytest.param("body", ["x"], id="body-list"),
    pytest.param("body", None, id="body-null"),
    pytest.param("lifecycle_state", 5, id="lifecycle-state"),
    pytest.param("recorded_at", 5, id="recorded-at"),
]

SKIPPED_DAMAGE = [
    pytest.param("body", 5, id="body"),
    pytest.param("recorded_at", 5, id="recorded-at"),
    *replaced.ENVELOPE_DAMAGE,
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


def _damage(project: Project, record_id: str, field: str, value: JsonValue) -> None:
    changed: dict[str, object] = {**project.get(record_id), field: value}
    revision = compute_revision(changed)
    changed["revision"] = revision
    with closing(sqlite3.connect(project.store_path / "canon.db")) as connection, connection:
        connection.execute(
            "UPDATE records SET record_json=?, revision=? WHERE record_id=?",
            (json.dumps(changed), revision, record_id),
        )


def _replace(project: Project, verb: str) -> tuple[str, str]:
    record_type, payload = REPLACEMENTS[verb]
    predecessor = _only(project, record_type)
    successor = replaced._replace_with_canon(project, verb, predecessor, payload)
    return predecessor["id"], successor


def _assert_named(response: Response, record_id: str) -> None:
    assert 500 <= response.status_code < 600, response.text
    assert response.headers["content-type"].startswith("application/json"), response.text
    assert record_id in response.json()["error"]


def _assert_not_found(response: Response, record_id: str) -> None:
    assert response.status_code == 404, response.text
    error = response.json()["error"]
    assert "not found" in error
    assert record_id in error


@pytest.mark.parametrize("route", list(seeded.ROUTES))
@pytest.mark.parametrize(("field", "value"), TEXT_FIELD_DAMAGE)
def test_every_route_names_a_live_record_with_a_field_that_is_not_text(
    project: Project, route: str, field: str, value: JsonValue
) -> None:
    record_id = _only(project, "score:phase")["id"]
    path = seeded.ROUTES[route].format(
        damaged=record_id,
        work_item=_only(project, "score:work-item")["id"],
        finding=_only(project, "tuner:finding")["id"],
        idea=_only(project, "composer:idea")["id"],
    )
    before = _get(project, path)
    assert before.status_code == 200, before.text

    _damage(project, record_id, field, value)

    _assert_named(_get(project, path), record_id)


@pytest.mark.parametrize("verb", list(REPLACEMENTS))
@pytest.mark.parametrize(("field", "value"), SKIPPED_DAMAGE)
def test_the_record_route_does_not_find_a_skipped_record(
    project: Project, verb: str, field: str, value: JsonValue
) -> None:
    predecessor, successor = _replace(project, verb)
    assert _get(project, f"/api/record?id={predecessor}").status_code == 200

    _damage(project, predecessor, field, value)

    _assert_not_found(_get(project, f"/api/record?id={predecessor}"), predecessor)
    assert _get(project, f"/api/record?id={successor}").status_code == 200


def test_the_record_route_does_not_find_a_corrected_record_with_a_bad_lifecycle_state(
    project: Project,
) -> None:
    predecessor, _ = _replace(project, "correct")

    _damage(project, predecessor, "lifecycle_state", 5)

    _assert_not_found(_get(project, f"/api/record?id={predecessor}"), predecessor)


@pytest.mark.parametrize("verb", list(REPLACEMENTS))
@pytest.mark.parametrize(
    ("field", "value"),
    [pytest.param("body", 5, id="body"), pytest.param("recorded_at", 5, id="recorded-at")],
)
def test_a_skipped_record_with_a_field_that_is_not_text_fails_no_other_route(
    project: Project, verb: str, field: str, value: JsonValue
) -> None:
    predecessor, successor = _replace(project, verb)

    _damage(project, predecessor, field, value)

    assert replaced._failed_routes(project, successor) == {}
