from __future__ import annotations

import json
import subprocess
import sys

import pytest
from canon_support import REPO, create
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from orchestra.canon.backend import open_backend
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.conductor.phases.progress.attention import gate_rows
from orchestra.views.read.store import catalog_records
from tests.boundary_failures import test_record_id_failures as seeded

record_template = seeded.record_template
project = seeded.project

ENVELOPE_DAMAGE = [
    pytest.param("payload", ["x"], id="payload"),
    pytest.param("relationships", ["x"], id="relationships"),
    pytest.param("subject", 5, id="subject"),
]


def _only(project: Project, record_type: str) -> Record:
    (record,) = project.list(record_type)
    return record


def _client(project: Project) -> TestClient:
    return TestClient(create_app(project), raise_server_exceptions=False)


def _gate_ids(project: Project) -> set[str]:
    return {row.record_id for row in gate_rows(catalog_records(project), "alpha")}


def _damage(project: Project, record_id: str, field: str, value: JsonValue) -> None:
    record = project.get(record_id)
    changed: Record = {**record}
    changed[field] = value
    open_backend(project.store_path).write_record(changed, expected_revision=record["revision"])


def _replace_with_canon(
    project: Project, verb: str, record: Record, payload: JsonObject, *extra: str
) -> str:
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "orchestra.canon",
            "--root",
            str(project.project_root),
            verb,
            "--id",
            record["id"],
            "--payload",
            json.dumps(payload),
            "--body",
            f"{record.get('body', '')}\n\nReplaced.",
            *extra,
        ],
        capture_output=True,
        text=True,
        cwd=REPO,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)["record"]["id"]


def _failed_routes(project: Project, record_id: str) -> dict[str, str]:
    ids = {
        "damaged": record_id,
        "work_item": _only(project, "score:work-item")["id"],
        "finding": _only(project, "tuner:finding")["id"],
        "idea": _only(project, "composer:idea")["id"],
    }
    client = _client(project)
    failed: dict[str, str] = {}
    for name, route in seeded.ROUTES.items():
        response = client.get(route.format(**ids))
        if response.status_code != 200:
            failed[name] = f"{response.status_code} {response.text[:200]}"
    return failed


def _assert_named(project: Project, record_id: str) -> None:
    response = _client(project).get("/api/snapshot")
    assert 500 <= response.status_code < 600, response.text
    assert record_id in response.json()["error"]


@pytest.mark.parametrize(
    ("record_type", "verb", "field", "key", "value", "repair"),
    [
        pytest.param(
            "score:effort",
            "supersede",
            "payload",
            "goal",
            ["later"],
            {"goal": "Goal of alpha"},
            id="effort-goal",
        ),
        pytest.param(
            "score:phase",
            "supersede",
            "payload",
            "title",
            ["later"],
            {"title": "Phase one"},
            id="phase-title",
        ),
        pytest.param(
            "score:effort",
            "supersede",
            "payload",
            "kind",
            ["later"],
            {"kind": "deliver"},
            id="effort-kind",
        ),
        pytest.param(
            "conductor:landing",
            "correct",
            "subject",
            None,
            5,
            {},
            id="landing-subject",
        ),
    ],
)
def test_a_canon_repair_of_a_bad_record_restores_every_route(
    project: Project,
    record_type: str,
    verb: str,
    field: str,
    key: str | None,
    value: JsonValue,
    repair: JsonObject,
) -> None:
    record = _only(project, record_type)
    damage = value if key is None else {**record["payload"], key: value}
    _damage(project, record["id"], field, damage)
    _assert_named(project, record["id"])

    extra = ("--subject", record["subject"]) if field == "subject" else ()
    successor = _replace_with_canon(project, verb, record, repair, *extra)

    assert _failed_routes(project, successor) == {}


@pytest.mark.parametrize(("field", "value"), ENVELOPE_DAMAGE)
def test_a_bad_superseded_record_fails_no_route(
    project: Project, field: str, value: JsonValue
) -> None:
    record = _only(project, "score:standing-constraint")
    successor = _replace_with_canon(project, "supersede", record, {"rule": "later"})
    assert _failed_routes(project, successor) == {}

    _damage(project, record["id"], field, value)

    assert _failed_routes(project, successor) == {}


@pytest.mark.parametrize(("field", "value"), ENVELOPE_DAMAGE)
def test_a_bad_corrected_record_fails_no_route(
    project: Project, field: str, value: JsonValue
) -> None:
    record = _only(project, "conductor:landing")
    successor = _replace_with_canon(project, "correct", record, {"head_sha": "def"})
    assert _failed_routes(project, successor) == {}

    _damage(project, record["id"], field, value)

    assert _failed_routes(project, successor) == {}


def test_a_bad_corrected_record_still_corrects_its_predecessor(project: Project) -> None:
    first = _only(project, "conductor:landing")
    middle = _replace_with_canon(project, "correct", first, {"head_sha": "def"})
    _replace_with_canon(project, "correct", project.get(middle), {"head_sha": "fed"})

    _damage(project, middle, "payload", ["x"])

    response = _client(project).get(f"/api/record?id={first['id']}")
    assert response.status_code == 200, response.text
    assert response.json()["record"]["derived"]["corrected"] is True


@pytest.mark.parametrize(
    ("record_type", "verb", "payload"),
    [
        pytest.param("score:standing-constraint", "supersede", {"rule": "later"}, id="superseding"),
        pytest.param("conductor:landing", "correct", {"head_sha": "def"}, id="correcting"),
    ],
)
def test_a_bad_successor_is_still_named(
    project: Project, record_type: str, verb: str, payload: JsonObject
) -> None:
    successor = _replace_with_canon(project, verb, _only(project, record_type), payload)

    _damage(project, successor, "payload", ["x"])

    _assert_named(project, successor)


def test_a_bad_correction_does_not_revive_the_record_it_corrected(project: Project) -> None:
    first = create(
        project,
        "tuner:check-run",
        "criterion-a",
        {
            "phase": "p",
            "criterion_id": "criterion-a",
            "revision": "abc",
            "result": "pass",
            "effort": "alpha",
            "method": "manual",
            "signed_by": "",
        },
    )
    assert first["id"] in _gate_ids(project)
    middle = _replace_with_canon(project, "correct", first, {"revision": "def"})
    _replace_with_canon(project, "correct", project.get(middle), {"criterion_id": "criterion-b"})

    _damage(project, middle, "subject", 5)

    response = _client(project).get("/api/snapshot")
    assert response.status_code == 200, response.text
    assert first["id"] not in _gate_ids(project)
