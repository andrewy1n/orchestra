"""Create and edit ideas from the dashboard."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from fastapi.testclient import TestClient
from httpx import Response

from dashboard.backend.server.app import create_app
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.composer import idea
from orchestra.composer.records import IDEA, read_idea
from orchestra.score.planning.artifact_records import publish

AUTH = {"origin": "http://localhost"}
FULL = {"problem": "Slow today.", "success": "Fast tomorrow."}


@pytest.fixture
def project(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "repo")
    seed_effort(project)
    create(project, "composer:area", "dash", {"title": "Dashboard"}, "## Scope\n\nScreens.")
    create(project, "composer:area", "metrics", {"title": "Metrics"}, "## Scope\n\nNumbers.")
    create(
        project,
        "composer:area",
        "retired",
        {"title": "Retired", "status": "retired", "replaced_by": "dash"},
        "## Scope\n\nOld.",
    )
    create(project, "composer:placement", "alpha", {"area": "dash"})
    return project


@pytest.fixture
def client(project: Project) -> Iterator[TestClient]:
    with TestClient(
        create_app(project), base_url="http://localhost", client=("127.0.0.1", 12345)
    ) as test_client:
        yield test_client


def post(
    client: TestClient,
    path: str,
    body: dict[str, object],
    headers: dict[str, str] | None = None,
) -> Response:
    return client.post(path, json=body, headers=AUTH if headers is None else headers)


def current(project: Project, subject: str) -> Record:
    record = project.find(IDEA, subject)
    assert record is not None
    return record


def test_a_title_alone_creates_an_idea_in_rough(project: Project, client: TestClient) -> None:
    response = post(client, "/api/ideas", {"title": "Title alone"})
    assert response.status_code == 200, response.text
    page = response.json()
    assert page["subject"] == "title-alone"
    assert page["stage"] == "rough"
    assert page["area"] == ""
    stored = read_idea(current(project, "title-alone"))
    assert stored.status == "open"
    assert stored.effort == ""
    assert stored.area == ""
    groups = {
        group["stage"]: [row["subject"] for row in group["ideas"]]
        for group in client.get("/api/ideas").json()["groups"]
    }
    assert "title-alone" in groups["rough"]


def test_all_fields_create_an_idea_with_its_area_and_no_effort(
    project: Project, client: TestClient
) -> None:
    response = post(
        client,
        "/api/ideas",
        {
            "title": "All fields",
            "area": "dash",
            "problem": "Slow today.",
            "success": "Fast tomorrow.",
            "question": "Why?",
        },
    )
    assert response.status_code == 200, response.text
    page = response.json()
    assert (page["stage"], page["area"], page["problem"], page["success"], page["question"]) == (
        "research",
        "dash",
        "Slow today.",
        "Fast tomorrow.",
        "Why?",
    )
    stored = read_idea(current(project, "all-fields"))
    assert stored.effort == ""
    assert stored.area == "dash"


@pytest.mark.parametrize(
    ("body", "match"),
    [
        ({"title": "  "}, "title is empty"),
        ({"title": "Taken"}, "already exists"),
        ({"title": "Unknown area", "area": "ghost"}, "unknown or retired area"),
        ({"title": "Retired area", "area": "retired"}, "unknown or retired area"),
    ],
)
def test_a_refused_create_writes_nothing(
    project: Project, client: TestClient, body: dict[str, object], match: str
) -> None:
    idea.open_idea(project, "Taken")
    before = [record["id"] for record in project.records() if record["record_type"] == IDEA]
    response = post(client, "/api/ideas", body)
    assert response.status_code == 400, response.text
    assert match in response.json()["error"]
    after = [record["id"] for record in project.records() if record["record_type"] == IDEA]
    assert after == before


def test_a_create_without_authorization_writes_nothing(
    project: Project, client: TestClient
) -> None:
    refused = client.post("/api/ideas", json={"title": "No origin"})
    assert refused.status_code == 403
    assert project.find(IDEA, "no-origin") is None
    plain = client.post(
        "/api/ideas",
        content='{"title": "Plain"}',
        headers={**AUTH, "content-type": "text/plain"},
    )
    assert plain.status_code == 415
    assert project.find(IDEA, "plain") is None


def test_edit_keeps_pins_labels_source_subject_and_other_body(
    project: Project, client: TestClient
) -> None:
    pin = publish(project, "notes", project.project_root / "notes.md", b"# Notes\n")["id"]
    idea.open_idea(
        project,
        "Pinned idea",
        area="dash",
        source="chat",
        labels=["docs"],
        problem="Old problem.",
        success="Old success.",
        question="Why?",
        body="## Notes\n\nKeep me.\n",
    )
    idea.research(project, "pinned-idea", [pin])
    page = client.get("/api/ideas/pinned-idea").json()
    response = post(
        client,
        "/api/ideas/pinned-idea/edit",
        {
            "title": "Renamed pinned idea",
            "area": "dash",
            "problem": "New problem.",
            "success": "New success.",
            "question": "Why?",
            "revision": page["revision"],
        },
    )
    assert response.status_code == 200, response.text
    saved = response.json()
    assert saved["subject"] == "pinned-idea"
    assert saved["title"] == "Renamed pinned idea"
    stored = current(project, "pinned-idea")
    parsed = read_idea(stored)
    assert parsed.artifact_pins == (pin,)
    assert parsed.labels == ("docs",)
    assert parsed.source == "chat"
    assert parsed.problem == "New problem."
    assert parsed.success == "New success."
    assert parsed.question == "Why?"
    body = stored.get("body") or ""
    assert body.splitlines()[0] == "# Renamed pinned idea"
    assert "## Notes" in body and "Keep me." in body


def test_an_unchanged_area_keeps_the_effort_and_a_changed_area_replaces_it(
    project: Project, client: TestClient
) -> None:
    idea.open_idea(project, "Effort idea", effort="alpha", **FULL)
    page = client.get("/api/ideas/effort-idea").json()
    assert page["area"] == "dash"
    kept = post(
        client,
        "/api/ideas/effort-idea/edit",
        {
            "title": "Effort idea",
            "area": "dash",
            "problem": "Slow today.",
            "success": "Fast tomorrow.",
            "question": "",
            "revision": page["revision"],
        },
    )
    assert kept.status_code == 200, kept.text
    stored = read_idea(current(project, "effort-idea"))
    assert stored.effort == "alpha"
    assert stored.area == ""
    changed = post(
        client,
        "/api/ideas/effort-idea/edit",
        {
            "title": "Effort idea",
            "area": "metrics",
            "problem": "Slow today.",
            "success": "Fast tomorrow.",
            "question": "",
            "revision": kept.json()["revision"],
        },
    )
    assert changed.status_code == 200, changed.text
    stored = read_idea(current(project, "effort-idea"))
    assert stored.area == "metrics"
    assert stored.effort == ""


def test_edit_writes_a_title_line_when_the_body_has_none(
    project: Project, client: TestClient
) -> None:
    project.create(
        record_type=IDEA,
        subject="untitled",
        payload={"status": "open", "area": "dash"},
        body="First line is not a heading.\n\n## Problem\n\nMissing title.\n",
    )
    page = client.get("/api/ideas/untitled").json()
    response = post(
        client,
        "/api/ideas/untitled/edit",
        {
            "title": "Now titled",
            "area": "dash",
            "problem": "Missing title.",
            "success": "",
            "question": "",
            "revision": page["revision"],
        },
    )
    assert response.status_code == 200, response.text
    body = current(project, "untitled").get("body") or ""
    assert body.splitlines()[0] == "# Now titled"
    assert "First line is not a heading." in body
    assert current(project, "untitled")["subject"] == "untitled"


def test_a_changed_idea_returns_409_and_keeps_the_store(
    project: Project, client: TestClient
) -> None:
    idea.open_idea(project, "Stale", **FULL)
    page = client.get("/api/ideas/stale").json()
    idea.edit_idea(
        project,
        "stale",
        title="Stale",
        area="",
        problem="Changed elsewhere.",
        success="Fast tomorrow.",
        question="",
        expected_revision=page["revision"],
    )
    response = post(
        client,
        "/api/ideas/stale/edit",
        {
            "title": "Stale",
            "area": "",
            "problem": "From the form.",
            "success": "Fast tomorrow.",
            "question": "",
            "revision": page["revision"],
        },
    )
    assert response.status_code == 409, response.text
    assert read_idea(current(project, "stale")).problem == "Changed elsewhere."


def test_a_closed_idea_has_no_edit_and_its_write_is_refused(
    project: Project, client: TestClient
) -> None:
    idea.open_idea(project, "Closed", **FULL)
    idea.dismiss(project, "closed", "obsolete")
    page = client.get("/api/ideas/closed").json()
    assert page["can_edit"] is False
    response = post(
        client,
        "/api/ideas/closed/edit",
        {
            "title": "Closed",
            "area": "",
            "problem": "Slow today.",
            "success": "Fast tomorrow.",
            "question": "",
            "revision": page["revision"],
        },
    )
    assert response.status_code == 400, response.text
    assert "not open" in response.json()["error"]
    assert read_idea(current(project, "closed")).status == "dismissed"


def test_the_question_cannot_change_while_research_is_pinned(
    project: Project, client: TestClient
) -> None:
    pin = publish(project, "notes", project.project_root / "notes.md", b"# Notes\n")["id"]
    idea.open_idea(project, "Locked", question="Why?", **FULL)
    idea.research(project, "locked", [pin])
    page = client.get("/api/ideas/locked").json()
    assert page["question_locked"] is True
    response = post(
        client,
        "/api/ideas/locked/edit",
        {
            "title": "Locked",
            "area": "",
            "problem": "Slow today.",
            "success": "Fast tomorrow.",
            "question": "A different question?",
            "revision": page["revision"],
        },
    )
    assert response.status_code == 400, response.text
    assert "pinned research" in response.json()["error"]
    assert read_idea(current(project, "locked")).question == "Why?"


def test_an_edit_without_authorization_writes_nothing(project: Project, client: TestClient) -> None:
    idea.open_idea(project, "Guarded", **FULL)
    page = client.get("/api/ideas/guarded").json()
    refused = client.post(
        "/api/ideas/guarded/edit",
        json={
            "title": "Guarded",
            "area": "",
            "problem": "Changed.",
            "success": "Fast tomorrow.",
            "question": "",
            "revision": page["revision"],
        },
    )
    assert refused.status_code == 403
    assert read_idea(current(project, "guarded")).problem == "Slow today."


def test_a_dismissal_without_authorization_writes_nothing(
    project: Project, client: TestClient
) -> None:
    idea.open_idea(project, "Kept", **FULL)
    refused = client.post("/api/ideas/kept/dismiss", json={"reason": "obsolete"})
    assert refused.status_code == 403
    assert read_idea(current(project, "kept")).status == "open"
    allowed = post(client, "/api/ideas/kept/dismiss", {"reason": "obsolete"})
    assert allowed.status_code == 200
    assert read_idea(current(project, "kept")).status == "dismissed"
