"""Oracles for promoted ideas listed under the area their effort is placed in."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from conftest import REPO_ROOT
from fastapi.testclient import TestClient

sys.path.insert(0, str(REPO_ROOT))
from dashboard.backend.server.app import create_app
from orchestra.canon.project import open_store


def _create(cli, record_type: str, subject: str, payload: dict, body: str | None = None) -> dict:
    args = ["create", "--type", record_type, "--subject", subject, "--payload", json.dumps(payload)]
    if body is not None:
        args.extend(["--body", body])
    result = cli(*args)
    assert result.returncode == 0, (
        f"create {record_type} {subject}: {result.stdout}\n{result.stderr}"
    )
    return json.loads(result.stdout)["record"]


def _effort(cli, subject: str) -> dict:
    return _create(cli, "score:effort", subject, {"goal": f"goal of {subject}", "kind": "deliver"})


def _area(cli, subject: str, title: str, scope: str) -> dict:
    return _create(cli, "composer:area", subject, {"title": title}, f"## Scope\n\n{scope}\n")


def _place(cli, effort: str, area: str) -> dict:
    return _create(cli, "composer:placement", effort, {"area": area})


def _idea(cli, subject: str, status: str = "open", text: str | None = None, **refs: str) -> dict:
    return _create(
        cli,
        "composer:idea",
        subject,
        {"status": status, "kind": "deliver", **refs},
        f"{text or 'text of ' + subject}\n",
    )


def _areas(store: Path) -> dict[str, dict]:
    client = TestClient(create_app(open_store(store)), raise_server_exceptions=False)
    response = client.get("/api/areas")
    assert response.status_code == 200, response.text
    body = response.json()
    assert isinstance(body, list), body
    return {item["subject"]: item for item in body}


def _idea_subjects(area: dict) -> list[str]:
    return sorted(idea["subject"] for idea in area["ideas"])


def test_r14_promoted_idea_shows_in_the_area_its_effort_is_placed_in(store, cli):
    _effort(cli, "alpha")
    _area(cli, "billing", "Billing", "Invoices.")
    _place(cli, "alpha", "billing")
    _idea(cli, "refund-flow", status="promoted", effort="alpha")
    ideas = {idea["subject"]: idea for idea in _areas(store)["billing"]["ideas"]}
    assert list(ideas) == ["refund-flow"]
    assert ideas["refund-flow"]["status"] == "promoted"
    assert ideas["refund-flow"]["effort"] == "alpha"


def test_r14_promoted_idea_does_not_show_in_an_area_its_effort_is_not_placed_in(store, cli):
    _effort(cli, "alpha")
    _area(cli, "billing", "Billing", "Invoices.")
    _area(cli, "search", "Search", "Ranking.")
    _place(cli, "alpha", "billing")
    _idea(cli, "refund-flow", status="promoted", effort="alpha")
    areas = _areas(store)
    assert _idea_subjects(areas["billing"]) == ["refund-flow"]
    assert _idea_subjects(areas["search"]) == []


def test_r14_promoted_idea_shows_in_the_placed_area_when_the_idea_names_no_area(store, cli):
    _effort(cli, "alpha")
    _area(cli, "billing", "Billing", "Invoices.")
    _place(cli, "alpha", "billing")
    _idea(cli, "unfiled", status="promoted", effort="alpha")
    areas = _areas(store)
    assert _idea_subjects(areas["billing"]) == ["unfiled"]
    assert not {i["subject"]: i for i in areas["billing"]["ideas"]}["unfiled"]["area"]


def test_open_idea_with_effort_shows_in_the_placed_area(store, cli):
    _effort(cli, "alpha")
    _area(cli, "billing", "Billing", "Invoices.")
    _area(cli, "search", "Search", "Ranking.")
    _place(cli, "alpha", "billing")
    _idea(cli, "refund-flow", effort="alpha")
    areas = _areas(store)
    assert _idea_subjects(areas["billing"]) == ["refund-flow"]
    assert _idea_subjects(areas["search"]) == []


def test_open_idea_with_unplaced_effort_shows_in_no_area(store, cli):
    _effort(cli, "alpha")
    _area(cli, "search", "Search", "Ranking.")
    _idea(cli, "orphaned", effort="alpha")
    assert _idea_subjects(_areas(store)["search"]) == []


def test_unplaced_effort_keeps_promoted_provenance_in_snapshot(store: Path) -> None:
    project = open_store(store)
    project.create(
        record_type="score:effort",
        subject="alpha",
        payload={"goal": "Ship unplaced work.", "kind": "deliver"},
    )
    project.create(
        record_type="composer:idea",
        subject="original-idea",
        payload={"status": "promoted", "effort": "alpha", "kind": "deliver"},
        body="Original delivery idea.",
    )
    project.create(
        record_type="composer:idea",
        subject="still-open",
        payload={"status": "open", "effort": "alpha", "kind": "deliver"},
        body="Open idea.",
    )
    with TestClient(create_app(project)) as client:
        response = client.get("/api/snapshot")
    assert response.status_code == 200, response.text
    [effort] = response.json()["efforts"]
    assert effort["area"] == ""
    assert effort["origin_ideas"] == [
        {"subject": "original-idea", "text": "Original delivery idea.", "state": "promoted"}
    ]
    assert [item["subject"] for item in effort["backlog"]] == ["still-open"]


def test_snapshot_origin_uses_current_phase_even_when_ids_sort_out_of_order(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = open_store(store)
    project.create(
        record_type="score:effort",
        subject="alpha",
        payload={"goal": "Ship alpha.", "kind": "deliver"},
    )
    phases = [
        project.create(
            record_type="score:phase",
            subject="delivery",
            payload={"effort": "alpha", "title": "Delivery", "ordinal": 1},
            body=(
                "## Problem\n\nShip the work.\n\n## Approach\n\nDeliver it."
                "\n\n## Exit criteria\n\nThe work ships.\n"
            ),
        )
        for _ in range(2)
    ]
    current_id = min(phase["id"] for phase in phases)
    latest_creation = max(datetime.fromisoformat(phase["recorded_at"]) for phase in phases)
    updated_at = latest_creation + timedelta(seconds=1)
    with monkeypatch.context() as clock:
        clock.setattr("orchestra.canon.project.now", updated_at.isoformat)
        project.update(current_id, transition="in_progress")
        project.update(current_id, transition="done")
    project.create(
        record_type="composer:idea",
        subject="alpha-origin",
        payload={
            "effort": "alpha",
            "phase": "delivery",
            "status": "promoted",
            "kind": "deliver",
        },
        body="Original idea for alpha.",
    )
    with TestClient(create_app(project)) as client:
        response = client.get("/api/snapshot")
    assert response.status_code == 200, response.text
    [effort] = response.json()["efforts"]
    assert [phase["state"] for phase in effort["phases"]] == ["done"]
    assert [origin["state"] for origin in effort["origin_ideas"]] == ["delivered"]


def test_snapshot_origin_keeps_own_phase_when_another_effort_reuses_its_subject(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = open_store(store)
    for effort in ("alpha", "beta"):
        project.create(
            record_type="score:effort",
            subject=effort,
            payload={"goal": f"Ship {effort}.", "kind": "deliver"},
        )
    body = (
        "## Problem\n\nShip the work.\n\n## Approach\n\nDeliver it."
        "\n\n## Exit criteria\n\nThe work ships.\n"
    )
    alpha = project.create(
        record_type="score:phase",
        subject="delivery",
        payload={"effort": "alpha", "title": "Delivery", "ordinal": 1},
        body=body,
    )
    project.update(alpha["id"], transition="in_progress")
    delivered = project.update(alpha["id"], transition="done")
    project.create(
        record_type="composer:idea",
        subject="alpha-origin",
        payload={"effort": "alpha", "phase": "delivery", "status": "promoted", "kind": "deliver"},
        body="Original idea for alpha.",
    )
    newer = datetime.fromisoformat(delivered["recorded_at"]) + timedelta(seconds=1)
    with monkeypatch.context() as clock:
        clock.setattr("orchestra.canon.record.now", newer.isoformat)
        project.create(
            record_type="score:phase",
            subject="delivery",
            payload={"effort": "beta", "title": "Delivery", "ordinal": 1},
            body=body,
        )
    assert project.validate() == []
    with TestClient(create_app(project)) as client:
        response = client.get("/api/snapshot")
    assert response.status_code == 200, response.text
    efforts = {effort["effort"]: effort for effort in response.json()["efforts"]}
    assert [origin["state"] for origin in efforts["alpha"]["origin_ideas"]] == ["delivered"]
    assert [phase["state"] for phase in efforts["beta"]["phases"]] == ["planned"]
