from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

import pytest
from dashboard_seed_support import seed_project
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from orchestra.canon.errors import RecordShapeError as CheckRunShapeError
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.views.read import store
from orchestra.views.read.task import load_task_detail

BAD_ID = "<cr:malformed>"


@pytest.fixture()
def project(tmp_path: Path) -> Project:
    return seed_project(tmp_path)


def _check_run(subject: str, drop: str) -> Record:
    payload: JsonObject = {
        "phase": "p",
        "criterion_id": "<acc:1>",
        "revision": "abcdef0123",
        "result": "pass",
        "method": "manual",
        "signed_by": "",
        "effort": "e",
    }
    del payload[drop]
    return {
        "id": BAD_ID,
        "record_type": "tuner:check-run",
        "subject": subject,
        "payload": payload,
        "lifecycle_state": "recorded",
        "relationships": {},
        "revision": "r1",
        "recorded_at": "2026-11-01T00:00:00Z",
    }


def _inject_into_subject_listing(monkeypatch: pytest.MonkeyPatch, extra: Record) -> None:
    real = store.list_records

    def listing(
        target: Project,
        record_type: str | None = None,
        *,
        state: str | None = None,
        subject: str | None = None,
        payload: Mapping[str, str] | None = None,
    ) -> list[Record]:
        rows = real(target, record_type, state=state, subject=subject, payload=payload)
        if subject and record_type is None:
            return [*rows, {**extra, "subject": subject}]
        return rows

    monkeypatch.setattr(store, "list_records", listing)


@pytest.mark.parametrize("field", ["criterion_id", "revision", "result", "method", "signed_by"])
def test_task_detail_http_reports_a_malformed_check_run_as_an_error_body(
    project: Project, monkeypatch: pytest.MonkeyPatch, field: str
) -> None:
    task = project.list("score:work-item")[0]
    _inject_into_subject_listing(monkeypatch, _check_run(task["subject"], field))
    client = TestClient(create_app(project), raise_server_exceptions=False)
    response = client.get(f"/api/task?id={task['id']}")
    assert response.status_code == 500, response.text
    assert BAD_ID in response.json()["error"]
    assert field in response.json()["error"]


def test_load_task_detail_raises_record_shape_error_for_a_malformed_check_run(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    task = project.list("score:work-item")[0]
    _inject_into_subject_listing(monkeypatch, _check_run(task["subject"], "criterion_id"))
    with pytest.raises(CheckRunShapeError, match="criterion_id"):
        load_task_detail(project, task["id"])


def test_task_detail_http_still_serves_a_store_without_malformed_records(
    project: Project,
) -> None:
    task = project.list("score:work-item")[0]
    client = TestClient(create_app(project), raise_server_exceptions=False)
    assert client.get(f"/api/task?id={task['id']}").status_code == 200
