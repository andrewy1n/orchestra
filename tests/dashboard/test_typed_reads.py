from __future__ import annotations

import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest
from dashboard_seed_support import seed_project
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from dashboard.backend.server.service import Reader
from orchestra.canon.backend import open_backend
from orchestra.canon.errors import StoreError
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.views.read import (
    records,
    store,
)


@pytest.fixture()
def project(tmp_path: Path) -> Project:
    return seed_project(tmp_path)


@pytest.fixture()
def failing_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store, "_catalog_cache", {})

    def fail(_project: Project) -> list[object]:
        raise StoreError("store unreadable")

    monkeypatch.setattr(Project, "records", fail)


def _ids(project: Project) -> dict[str, str]:
    return {
        "idea": project.list("composer:idea")[0]["id"],
        "question": project.list("tuner:finding")[0]["id"],
        "task": project.list("score:work-item")[0]["id"],
    }


SOFT_TYPES = [
    "score:specification",
    "score:design",
    "conductor:assessment",
    "conductor:integration-report",
    "conductor:proof-packet",
    "conductor:release",
    "score:position",
    "composer:idea",
    "score:milestone",
    "composer:area",
]

ROUTES: list[Callable[[dict[str, str]], str]] = [
    lambda _ids: "/api/snapshot",
    lambda _ids: "/api/hub",
    lambda _ids: "/api/areas",
    lambda _ids: "/api/phase?effort=e&phase=p",
    lambda ids: f"/api/task?id={ids['task']}",
    lambda ids: f"/api/record?id={ids['task']}",
    lambda ids: f"/api/backlog?effort=e&id={ids['idea']}",
]
ROUTE_NAMES = [
    "snapshot",
    "hub",
    "areas",
    "phase",
    "task",
    "record",
    "backlog",
]


@pytest.mark.parametrize("route", ROUTES, ids=ROUTE_NAMES)
def test_http_required_read_fails_with_error_body(
    project: Project, failing_reads: None, route: Callable[[dict[str, str]], str]
) -> None:
    ids = _ids(project)
    client = TestClient(create_app(project), raise_server_exceptions=False)
    response = client.get(route(ids))
    assert response.status_code == 500, response.text
    assert "catalog read failed" in response.json()["error"]


def test_list_records_required_read_fails_raises_model_error(
    project: Project, failing_reads: None
) -> None:
    with pytest.raises(store.ModelError, match="failed"):
        store.list_records(project, "score:effort")


def test_list_records_required_read_fails_for_untyped_listing(
    project: Project, failing_reads: None
) -> None:
    with pytest.raises(store.ModelError, match="failed"):
        store.list_records(project, subject="e")


def test_get_record_required_read_fails_raises_model_error(
    project: Project, failing_reads: None
) -> None:
    with pytest.raises(store.ModelError, match="catalog read failed") as caught:
        store.get_record(project, _ids(project)["task"])
    assert type(caught.value) is store.ModelError


def test_catalog_records_required_read_fails_raises_model_error(
    project: Project, failing_reads: None
) -> None:
    with pytest.raises(store.ModelError, match="catalog read failed") as caught:
        store.load_catalog(project, store.current_token(project))
    assert type(caught.value) is store.ModelError


def test_soft_record_types_required_read_fails_raises_model_error(
    project: Project, failing_reads: None
) -> None:
    for record_type in SOFT_TYPES:
        with pytest.raises(store.ModelError):
            records.list_records(project, record_type)


def test_get_record_classifies_missing_and_wrong_type(project: Project) -> None:
    with pytest.raises(store.ModelNotFoundError, match="unknown record"):
        store.get_record(project, "rec-00000000-0000-0000-0000-000000000000")
    with pytest.raises(store.ModelNotFoundError, match="unsafe record id 'rec-missing'"):
        store.get_record(project, "rec-missing")
    with pytest.raises(store.ModelNotFoundError, match="score:work-item"):
        store.get_record(project, _ids(project)["task"], "score:phase")
    with pytest.raises(store.ModelError, match="unknown record type") as caught:
        store.get_record(project, _ids(project)["task"], "not-a-type")
    assert type(caught.value) is store.ModelError


def test_get_record_classifies_skipped_record_as_missing(project: Project) -> None:
    task = project.get(_ids(project)["task"])
    project.supersede(task["id"], payload={"title": "Replacement"})
    original = project.get(task["id"])
    damaged: Record = {**original, "payload": {**original["payload"], "title": 5}}
    open_backend(project.store_path).write_record(damaged, expected_revision=original["revision"])

    with pytest.raises(store.ModelNotFoundError, match=f"record {task['id']} not found"):
        store.get_record(project, task["id"])


@pytest.mark.parametrize(
    ("stored", "cause"),
    [
        ("json_set(record_json, '$.body', 'tampered')", "revision tamper detected"),
        ("'not json'", "Expecting value"),
    ],
    ids=["revision-tamper", "non-json"],
)
def test_damaged_row_raises_plain_model_error(project: Project, stored: str, cause: str) -> None:
    record_id = _ids(project)["task"]
    with closing(sqlite3.connect(project.store_path / "canon.db")) as connection, connection:
        connection.execute(
            f"UPDATE records SET record_json={stored} WHERE record_id=?", (record_id,)
        )

    with pytest.raises(store.ModelError, match=cause) as direct:
        store.get_record(project, record_id)
    assert type(direct.value) is store.ModelError

    with pytest.raises(store.ModelError, match=cause) as catalog:
        store.load_catalog(project, store.current_token(project))
    assert type(catalog.value) is store.ModelError


def test_dashboard_lookups_classify_missing_items(project: Project) -> None:
    reader = Reader(project)
    with pytest.raises(store.ModelNotFoundError, match="effort missing not found"):
        reader.deliver("missing", "p")
    with pytest.raises(store.ModelNotFoundError, match="phase missing not found in e"):
        reader.phase("e", "missing")
    with pytest.raises(store.ModelNotFoundError, match="blueprint phase p not found in e"):
        reader.phase_review("e", "p")
    with pytest.raises(store.ModelNotFoundError, match="backlog item rec-missing not found"):
        reader.backlog("e", "rec-missing")
