"""Oracles for the idea fields on the work hub backlog."""

from __future__ import annotations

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

FIELDS = ("kind", "labels", "area", "state")


def _create(cli, record_type: str, subject: str, payload: dict, body: str | None = None) -> dict:
    args = ["create", "--type", record_type, "--subject", subject, "--payload", json.dumps(payload)]
    if body is not None:
        args.extend(["--body", body])
    result = cli(*args)
    assert result.returncode == 0, (
        f"create {record_type} {subject}: {result.stdout}\n{result.stderr}"
    )
    return json.loads(result.stdout)["record"]


def _seed(cli) -> dict:
    _create(cli, "score:effort", "alpha", {"goal": "goal of alpha", "kind": "deliver"})
    _create(cli, "composer:area", "billing", {"title": "Billing"}, "## Scope\n\nInvoices.\n")
    _create(cli, "composer:placement", "alpha", {"area": "billing"})
    return _create(
        cli,
        "composer:idea",
        "refund-flow",
        {"effort": "alpha", "status": "open", "kind": "repair", "labels": ["docs", "security"]},
        "refund flow is broken\n",
    )


def _client(store: Path) -> TestClient:
    return TestClient(create_app(open_store(store)), raise_server_exceptions=False)


def _hub_item(client: TestClient, subject: str) -> dict:
    snapshot = client.get("/api/snapshot")
    assert snapshot.status_code == 200, snapshot.text
    efforts = {view["effort"]: view for view in snapshot.json()["efforts"]}
    return next(item for item in efforts["alpha"]["backlog"] if item["subject"] == subject)


def test_fields_on_summary_and_item(store, cli):
    idea = _seed(cli)
    client = _client(store)
    summary = _hub_item(client, "refund-flow")
    detail = client.get("/api/backlog", params={"effort": "alpha", "id": idea["id"]})
    assert detail.status_code == 200, detail.text
    for row in (summary, detail.json()["item"]):
        assert row["kind"] == "repair"
        assert row["labels"] == ["docs", "security"]
        assert row["area"] == "billing"
        assert row["state"] == "open"


def test_blank_labels_and_area_when_the_idea_has_none(store, cli):
    _create(cli, "score:effort", "alpha", {"goal": "goal of alpha", "kind": "deliver"})
    _create(
        cli,
        "composer:idea",
        "bare",
        {"effort": "alpha", "status": "open", "kind": "deliver"},
        "a bare idea\n",
    )
    row = _hub_item(_client(store), "bare")
    assert (row["kind"], row["labels"], row["area"]) == ("deliver", [], "")
    assert row["state"] == "open"


def test_matches_areas_page(store, cli):
    _seed(cli)
    client = _client(store)
    hub = _hub_item(client, "refund-flow")
    areas = {area["subject"]: area for area in client.get("/api/areas").json()}
    page = next(idea for idea in areas["billing"]["ideas"] if idea["subject"] == "refund-flow")
    assert hub["area"] == "billing"
    for field in ("kind", "labels", "state"):
        assert hub[field] == page[field], field


def test_open_only(store, cli):
    _seed(cli)
    _create(
        cli,
        "composer:idea",
        "thrown-out",
        {"effort": "alpha", "status": "dismissed", "dismissed_reason": "unrecorded"},
        "dropped\n",
    )
    _create(cli, "composer:idea", "moved-on", {"effort": "alpha", "status": "promoted"}, "moved\n")
    snapshot = _client(store).get("/api/snapshot").json()
    alpha = next(view for view in snapshot["efforts"] if view["effort"] == "alpha")
    assert [(item["subject"], item["state"]) for item in alpha["backlog"]] == [
        ("refund-flow", "open")
    ]


def test_hub_lists_carry_idea_kind_labels_and_area(store, cli):
    _seed(cli)
    body = _client(store).get("/api/hub").json()
    for key in ("open_ideas", "work_next"):
        item = next(row for row in body[key] if row["title"] == "refund flow is broken")
        assert item["kind"] == "idea"
        assert (item["idea_kind"], item["labels"], item["area"]) == (
            "repair",
            ["docs", "security"],
            "billing",
        )


def test_hub_items_that_are_not_ideas_have_blank_idea_fields(store, cli):
    _seed(cli)
    body = _client(store).get("/api/hub").json()
    others = [row for row in body["active_phases"] + body["needs_you"]]
    assert all((row["idea_kind"], row["labels"], row["area"]) == ("", [], "") for row in others)
