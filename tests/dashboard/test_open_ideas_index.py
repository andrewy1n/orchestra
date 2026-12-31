from pathlib import Path

from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from orchestra.canon.project import Project, open_store
from orchestra.canon.types import JsonObject


def _area(project: Project, subject: str) -> None:
    project.create(
        record_type="composer:area",
        subject=subject,
        payload={"title": subject.title()},
        body="## Scope\n\nDashboard ideas.",
    )


def _idea(project: Project, subject: str, **fields: str) -> str:
    payload: JsonObject = {"status": "open", **fields}
    return project.create(
        record_type="composer:idea", subject=subject, payload=payload, body=f"Summary of {subject}."
    )["id"]


def _read(project: Project) -> dict[str, JsonObject]:
    with TestClient(create_app(project)) as client:
        response = client.get("/api/ideas")
    assert response.status_code == 200, response.text
    return {row["subject"]: row for group in response.json()["groups"] for row in group["ideas"]}


def test_r1_lists_each_current_idea_once_with_its_stage(store: Path) -> None:
    project = open_store(store)
    old = _idea(project, "revised", kind="deliver")
    current = project.supersede(old, payload={"kind": "evaluate"})["record"]
    _idea(project, "promoted", status="promoted")
    _idea(project, "dismissed", status="dismissed", dismissed_reason="obsolete")
    ideas = _read(project)
    assert {subject: row["stage"] for subject, row in ideas.items()} == {
        "revised": "rough",
        "promoted": "promoted",
        "dismissed": "dismissed",
    }
    assert ideas["revised"]["id"] == current["id"]
    assert ideas["revised"]["title"] == "Summary of revised."
    assert "kind" not in ideas["revised"]


def test_r5_includes_open_ideas_without_an_active_area(store: Path) -> None:
    project = open_store(store)
    project.create(
        record_type="score:effort",
        subject="unplaced-effort",
        payload={"goal": "Unplaced work.", "kind": "deliver"},
    )
    _idea(project, "unplaced", kind="evaluate")
    _idea(project, "linked-unplaced", effort="unplaced-effort", kind="deliver")
    ideas = _read(project)
    assert set(ideas) == {"linked-unplaced", "unplaced"}
    assert all(idea["area"] == "" for idea in ideas.values())
    assert all(idea["area_title"] == "Unassigned" for idea in ideas.values())


def test_r7_uses_effective_effort_placement(store: Path) -> None:
    project = open_store(store)
    _area(project, "old")
    _area(project, "target")
    project.create(
        record_type="score:effort",
        subject="example",
        payload={"goal": "Test idea placement.", "kind": "deliver"},
    )
    project.create(record_type="composer:placement", subject="example", payload={"area": "target"})
    _idea(project, "linked", effort="example", kind="deliver")
    idea = _read(project)["linked"]
    assert idea["area"] == "target"
    assert idea["area_title"] == "Target"


def test_an_idea_from_a_closed_effort_is_listed_and_readable(store: Path) -> None:
    project = open_store(store)
    project.create(
        record_type="score:effort",
        subject="closed",
        payload={"goal": "Closed effort.", "kind": "deliver", "status": "closed"},
    )
    closed_id = _idea(project, "from-closed", effort="closed", kind="deliver")
    ideas = _read(project)
    assert ideas["from-closed"]["id"] == closed_id
    with TestClient(create_app(project)) as client:
        assert client.get("/api/ideas/from-closed").status_code == 200
        assert client.get(f"/api/ideas/{closed_id}").status_code == 200
