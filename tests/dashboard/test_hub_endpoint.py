"""Oracles for the read-only hub endpoint of the web dashboard."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from conftest import REPO_ROOT
from fastapi.testclient import TestClient

sys.path.insert(0, str(REPO_ROOT))
from dashboard.backend.server.app import create_app
from orchestra.canon.project import open_store

HUB_KEYS = {
    "work_next",
    "needs_you",
    "active_phases",
    "milestone_deliveries",
    "planned_milestones",
    "generated_at",
    "sync_error",
}


def _create(cli, record_type: str, subject: str, payload: dict, body: str | None = None) -> dict:
    args = ["create", "--type", record_type, "--subject", subject, "--payload", json.dumps(payload)]
    if body is not None:
        args.extend(["--body", body])
    result = cli(*args)
    assert result.returncode == 0, (
        f"create {record_type} {subject}: {result.stdout}\n{result.stderr}"
    )
    return json.loads(result.stdout)["record"]


def _open_idea(cli) -> None:
    _create(cli, "score:effort", "alpha", {"goal": "ship alpha", "kind": "deliver"})
    _create(
        cli,
        "composer:idea",
        "an-idea",
        {"effort": "alpha", "status": "open", "kind": "deliver", "source": "chat"},
        "text of an-idea\n",
    )


def _client(store: Path) -> TestClient:
    return TestClient(create_app(open_store(store)), raise_server_exceptions=False)


def _digest(store: Path) -> dict[str, str]:
    return {
        str(path.relative_to(store)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(store.rglob("*"))
        if path.is_file()
        and ".git" not in path.relative_to(store).parts
        and not path.name.endswith((".db-wal", ".db-shm"))
    }


def test_r11_get_hub_returns_the_typed_shape(store, cli):
    _open_idea(cli)
    response = _client(store).get("/api/hub")
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == HUB_KEYS
    for key in HUB_KEYS - {"generated_at", "sync_error"}:
        assert isinstance(body[key], list), body
    assert isinstance(body["generated_at"], str)
    assert body["sync_error"] == ""


def test_get_hub_counts_untriaged_ideas_in_one_item(store, cli):
    _open_idea(cli)
    client = _client(store)
    body = client.get("/api/hub").json()
    assert body["work_next"] == body["needs_you"]
    [item] = body["needs_you"]
    assert (item["kind"], item["effort"], item["href"]) == ("ideas-to-triage", "", "#/ideas")
    assert item["title"] == "Triage 1 idea"

    _create(cli, "composer:area", "billing", {"title": "Billing"}, "## Scope\n\nText.\n")
    _create(cli, "composer:placement", "alpha", {"area": "billing"})

    assert client.get("/api/hub").json()["needs_you"] == []


def test_r11_post_to_hub_is_rejected_with_405(store):
    response = _client(store).post("/api/hub", json={})
    assert response.status_code == 405, response.text


def test_r11_put_and_delete_to_hub_are_rejected_with_405(store):
    client = _client(store)
    assert client.put("/api/hub", json={}).status_code == 405
    assert client.delete("/api/hub").status_code == 405


def test_r11_get_hub_leaves_store_records_unchanged(store, cli):
    _open_idea(cli)
    target = open_store(store, read_only=True)
    token = target.change_token()
    before = _digest(store)
    response = _client(store).get("/api/hub")
    assert response.status_code == 200, response.text
    assert _digest(store) == before
    assert target.change_token() == token


def test_hub_fails_when_a_milestone_run_file_cannot_be_read(store: Path) -> None:
    root = store / ".git" / "orchestra" / "milestone" / "launch"
    run = root / "runs" / "r1"
    run.mkdir(parents=True)
    (root / "latest.json").write_text('{"run_id": "r1"}', encoding="utf-8")
    (run / "result.json").write_text("{", encoding="utf-8")

    response = _client(store).get("/api/hub")

    assert response.status_code == 500, response.text
    assert "result.json" in response.json()["error"]


def test_token_moves_when_a_milestone_run_starts_and_ends(store: Path, cli) -> None:
    import fcntl
    import os

    _create(cli, "score:effort", "alpha", {"goal": "ship alpha", "kind": "deliver"})
    _create(
        cli,
        "score:milestone",
        "launch",
        {"title": "Launch", "ordinal": 1, "effort": "alpha"},
        "## Goal\n\nShip launch.\n\n## Exit criteria\n\n- It works.\n",
    )
    _create(
        cli,
        "score:phase",
        "one",
        {"title": "One", "ordinal": 1, "effort": "alpha", "milestone": "launch"},
        "## Problem\n\nP.\n\n## Approach\n\nA.\n\n## Exit criteria\n\nE.\n",
    )
    client = _client(store)
    before = client.get("/api/token").json()["token"]
    lock = store / ".git" / "orchestra" / "milestone" / "launch" / "driver.lock"
    lock.parent.mkdir(parents=True)
    fd = os.open(lock, os.O_CREAT | os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        started = client.get("/api/token").json()["token"]
    finally:
        os.close(fd)
    ended = client.get("/api/token").json()["token"]

    assert started != before
    assert ended != started
