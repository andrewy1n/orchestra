"""FastAPI write oracles: JSON body, no query string.

Drives ``dashboard.backend.server.app.create_app``.
"""

from __future__ import annotations

import sys

import pytest

pytest.importorskip("fastapi")
import helpers as h
from conftest import REPO_ROOT
from fastapi.testclient import TestClient

sys.path.insert(0, str(REPO_ROOT))
from dashboard.backend.server.app import create_app
from orchestra.canon.project import open_store


@pytest.fixture()
def defs(resolved_contract):
    return h.record_defs_by_id(resolved_contract)


def _goal(cli, defs) -> None:
    h.create_generic_record(
        cli,
        defs,
        "score:effort",
        subject="alpha",
        extra_payload={"goal": "ship alpha", "kind": "deliver"},
    )


def _client(store) -> TestClient:
    target = open_store(store)
    try:
        app = create_app(target)
    except Exception as exc:
        raise AssertionError(f"create_app failed: {exc}") from exc
    return TestClient(
        app,
        base_url="http://localhost",
        client=("127.0.0.1", 12345),
        raise_server_exceptions=False,
    )


def _snapshot(client: TestClient) -> dict:
    response = client.get("/api/snapshot")
    assert response.status_code == 200, response.text
    return response.json()


def test_r1_idea_dismiss(store, cli, defs):
    _goal(cli, defs)
    h.create_generic_record(
        cli,
        defs,
        "composer:idea",
        subject="park-me",
        extra_payload={"effort": "alpha", "status": "open", "kind": "deliver", "source": "chat"},
    )
    client = _client(store)
    raw = next(
        item
        for view in _snapshot(client)["efforts"]
        for item in view["backlog"]
        if item["status"] == "open"
    )
    response = client.post(
        f"/api/ideas/{raw['subject']}/dismiss",
        json={"reason": "wont-do"},
        headers={"origin": "http://localhost"},
    )
    assert 200 <= response.status_code < 300, response.text
    remaining = [
        item
        for view in _snapshot(client)["efforts"]
        for item in view["backlog"]
        if item["id"] == raw["id"]
    ]
    assert remaining == []


def test_needs_route_is_gone(store):
    client = _client(store)
    assert client.get("/api/needs", params={"effort": "alpha", "id": "x"}).status_code == 404
    assert client.post("/api/needs", json={"id": "x"}).status_code in (404, 405)
    assert "/api/needs" not in client.get("/openapi.json").json()["paths"]


def test_r3_openapi(store):
    client = _client(store)
    response = client.get("/openapi.json")
    assert response.status_code == 200, response.text
