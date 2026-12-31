"""The ideas list, the idea page, the dismissal and the origin of phases and milestones."""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject
from orchestra.composer import idea
from orchestra.composer.records import IDEA
from orchestra.score.planning.artifact_records import publish

FULL: dict[str, str] = {"problem": "Slow today.", "success": "Fast tomorrow."}
AUTH = {"origin": "http://localhost"}


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return make_project(tmp_path / "repo")


@pytest.fixture
def client(project: Project) -> Iterator[TestClient]:
    with TestClient(
        create_app(project), base_url="http://localhost", client=("127.0.0.1", 12345)
    ) as test_client:
        yield test_client


def open_idea(
    project: Project,
    title: str,
    *,
    problem: str | None = None,
    success: str | None = None,
    question: str | None = None,
    area: str | None = None,
    labels: Sequence[str] = (),
) -> str:
    return idea.open_idea(
        project,
        title,
        problem=problem,
        success=success,
        question=question,
        area=area,
        labels=labels,
    )["id"]


def revision(project: Project, subject: str, data: bytes, supersedes: str | None = None) -> str:
    path = project.project_root / f"{subject}.md"
    return publish(project, subject, path, data, supersedes=supersedes)["id"]


def groups(client: TestClient) -> dict[str, list[str]]:
    response = client.get("/api/ideas")
    assert response.status_code == 200, response.text
    return {
        group["stage"]: sorted(row["subject"] for row in group["ideas"])
        for group in response.json()["groups"]
    }


def seed_phase_work(project: Project) -> None:
    seed_effort(project)
    create(
        project,
        "score:milestone",
        "m1",
        {"title": "Milestone one", "ordinal": 1, "effort": "alpha"},
    )
    create(
        project,
        "score:phase",
        "p2",
        {"title": "Phase two", "ordinal": 2, "effort": "alpha", "milestone": "m1"},
    )


def test_each_stage_has_its_group_in_a_fixed_order(project: Project, client: TestClient) -> None:
    open_idea(project, "Ready idea", **FULL)
    open_idea(project, "Research idea", question="Why slow?", **FULL)
    open_idea(project, "Rough idea")
    pinned = open_idea(project, "Pinned idea", question="Why?", **FULL)
    idea.research(project, "pinned-idea", [revision(project, "findings", b"# Findings\n")])
    open_idea(project, "Answered idea", question="Why?", **FULL)
    idea.research(project, "answered-idea", [revision(project, "answer-notes", b"# Notes\n")])
    idea.answer(project, "answered-idea", "Because of the cache.")
    open_idea(project, "Dismissed idea", **FULL)
    idea.dismiss(project, "dismissed-idea", "obsolete")
    seed_phase_work(project)
    open_idea(project, "Promoted idea", **FULL)
    idea.promote(project, "promoted-idea", phase="p1")

    response = client.get("/api/ideas")

    assert response.status_code == 200
    body = response.json()
    assert [(g["stage"], g["title"], g["open"]) for g in body["groups"]] == [
        ("ready", "Ready to promote", True),
        ("research", "Needs research", True),
        ("rough", "Rough", True),
        ("promoted", "Promoted", False),
        ("answered", "Answered", False),
        ("dismissed", "Dismissed", False),
    ]
    assert groups(client) == {
        "ready": ["pinned-idea", "ready-idea"],
        "research": ["research-idea"],
        "rough": ["rough-idea"],
        "promoted": ["promoted-idea"],
        "answered": ["answered-idea"],
        "dismissed": ["dismissed-idea"],
    }
    assert pinned


def test_an_empty_group_is_not_listed(project: Project, client: TestClient) -> None:
    open_idea(project, "Rough idea")
    assert groups(client) == {"rough": ["rough-idea"]}


def test_a_rough_idea_names_the_section_it_lacks(project: Project, client: TestClient) -> None:
    open_idea(project, "No success", problem="Slow.")
    open_idea(project, "No problem", success="Fast.")
    open_idea(project, "Neither")
    rows = {
        row["subject"]: row for g in client.get("/api/ideas").json()["groups"] for row in g["ideas"]
    }
    assert rows["no-success"]["line"] == "Needs a success statement"
    assert rows["no-problem"]["line"] == "Needs a problem"
    assert rows["neither"]["line"] == "Needs a problem and a success statement"
    detail = client.get("/api/ideas/no-success").json()
    assert (detail["stage"], detail["action"], detail["missing"]) == (
        "rough",
        "finish",
        ["Success"],
    )


def test_the_page_returns_sections_and_the_next_step(project: Project, client: TestClient) -> None:
    open_idea(project, "Ready idea", **FULL)
    page = client.get("/api/ideas/ready-idea").json()
    assert (page["stage"], page["action"], page["can_dismiss"]) == ("ready", "promote", True)
    assert (page["problem"], page["success"], page["question"], page["answer"]) == (
        "Slow today.",
        "Fast tomorrow.",
        "",
        "",
    )
    assert "ready-idea" in page["prompts"]["promote_phase"]
    assert page["prompts"]["promote_phase"].endswith("one phase")
    assert page["prompts"]["promote_milestone"].endswith("a milestone")
    assert page["prompts"]["research"] is None
    assert page["area_title"] == "Unassigned"

    open_idea(project, "Needs a study", question="What costs most?", **FULL)
    study = client.get("/api/ideas/needs-a-study").json()
    assert (study["stage"], study["action"]) == ("research", "research")
    assert "needs-a-study" in study["prompts"]["research"]
    assert study["prompts"]["promote_phase"] is None


def test_the_page_numbers_the_pinned_revisions_and_the_newest(
    project: Project, client: TestClient
) -> None:
    first = revision(project, "findings", b"# One\n")
    second = revision(project, "findings", b"# Two\n", supersedes=first)
    third = revision(project, "findings", b"# Three\n", supersedes=second)
    other = revision(project, "other-notes", b"# Other\n")
    open_idea(project, "Studied", question="Why?", **FULL)
    idea.research(project, "studied", [second, other])

    page = client.get("/api/ideas/studied").json()

    assert page["stage"] == "ready"
    by_subject = {pin["subject"]: pin for pin in page["research"]}
    assert (
        by_subject["findings"]["revision"],
        by_subject["findings"]["ordinal"],
        by_subject["findings"]["newest_ordinal"],
        by_subject["findings"]["newest_revision"],
    ) == (second, 2, 3, third)
    assert (
        by_subject["findings"]["compare_href"] == f"#/artifacts/findings/compare/{second}/{third}"
    )
    assert by_subject["findings"]["href"] == f"#/artifacts/findings/{second}"
    assert (by_subject["other-notes"]["ordinal"], by_subject["other-notes"]["newest_ordinal"]) == (
        1,
        1,
    )
    assert by_subject["other-notes"]["compare_href"] is None


def test_the_page_returns_labels_and_the_area(project: Project, client: TestClient) -> None:
    create(project, "composer:area", "dash", {"title": "Dashboard"}, "## Scope\n\nScreens.")
    open_idea(project, "Labelled", area="dash", labels=["performance", "docs"], **FULL)
    page = client.get("/api/ideas/labelled").json()
    assert page["labels"] == ["performance", "docs"]
    assert (page["area"], page["area_title"]) == ("dash", "Dashboard")
    row = client.get("/api/ideas").json()["groups"][0]["ideas"][0]
    assert (row["area"], row["area_title"]) == ("dash", "Dashboard")


def test_an_earlier_record_id_finds_the_current_idea(project: Project, client: TestClient) -> None:
    first = open_idea(project, "Revised", **FULL)
    record = project.resolve(IDEA, "revised")
    successor = project.supersede(
        first, payload={"labels": ["docs"]}, expected_revision=record["revision"]
    )["record"]
    assert successor["id"] != first

    old = client.get(f"/api/ideas/{first}")
    new = client.get(f"/api/ideas/{successor['id']}")
    by_subject = client.get("/api/ideas/revised")

    assert old.status_code == new.status_code == by_subject.status_code == 200
    assert old.json()["id"] == successor["id"] == by_subject.json()["id"]
    assert old.json()["labels"] == ["docs"]


def test_an_unknown_subject_is_not_found(client: TestClient) -> None:
    for path in ("/api/ideas/no-such-idea", "/api/ideas/rec-0000"):
        response = client.get(path)
        assert response.status_code == 404
        assert "not found" in response.json()["error"]
    refused = client.post(
        "/api/ideas/no-such-idea/dismiss", json={"reason": "obsolete"}, headers=AUTH
    )
    assert refused.status_code == 404


def test_a_promoted_idea_shows_the_work_it_became(project: Project, client: TestClient) -> None:
    seed_phase_work(project)
    open_idea(project, "To phase", **FULL)
    open_idea(project, "To milestone", **FULL)
    idea.promote(project, "to-phase", phase="p1")
    idea.promote(project, "to-milestone", milestone="m1")

    phase = client.get("/api/ideas/to-phase").json()
    milestone = client.get("/api/ideas/to-milestone").json()

    assert (phase["stage"], phase["action"], phase["can_dismiss"]) == ("promoted", None, False)
    assert phase["work"] == {
        "kind": "phase",
        "subject": "p1",
        "title": "Phase one",
        "state": "in progress",
        "href": "#/phase/alpha/p1",
    }
    assert milestone["work"]["kind"] == "milestone"
    assert milestone["work"]["title"] == "Milestone one"
    assert milestone["work"]["href"] == "#/milestone/alpha/m1"


def test_a_dismissal_goes_through_the_command_and_changes_the_stage(
    project: Project, client: TestClient
) -> None:
    open_idea(project, "Old", **FULL)
    open_idea(project, "New", **FULL)

    done = client.post("/api/ideas/old/dismiss", json={"reason": "obsolete"}, headers=AUTH)
    replaced = client.post(
        "/api/ideas/new/dismiss",
        json={"reason": "duplicate", "replaced_by": "old"},
        headers=AUTH,
    )

    assert done.status_code == replaced.status_code == 200
    assert groups(client) == {"dismissed": ["new", "old"]}
    stored = project.resolve(IDEA, "new")
    assert stored["payload"]["dismissed_reason"] == "duplicate"
    assert stored["payload"]["replaced_by"] == "old"
    row = {r["subject"]: r for r in client.get("/api/ideas").json()["groups"][0]["ideas"]}
    assert row["old"]["line"] == "Obsolete"
    assert row["new"]["line"] == "Duplicate: old"


def test_a_refused_dismissal_returns_the_reason_and_writes_nothing(
    project: Project, client: TestClient
) -> None:
    open_idea(project, "Kept", **FULL)
    before = project.resolve(IDEA, "kept")
    cases: list[tuple[JsonObject, str]] = [
        ({"reason": "because"}, "dismiss needs a reason"),
        ({"reason": "duplicate"}, "needs replaced_by"),
        ({"reason": "obsolete", "replaced_by": "other"}, "replaced_by applies only"),
    ]
    for body, message in cases:
        response = client.post("/api/ideas/kept/dismiss", json=body, headers=AUTH)
        assert response.status_code == 400, body
        assert message in response.json()["error"]
    bad = client.post("/api/ideas/kept/dismiss", json={"nothing": 1}, headers=AUTH)
    assert bad.status_code == 400
    assert project.resolve(IDEA, "kept") == before
    assert groups(client) == {"ready": ["kept"]}

    client.post("/api/ideas/kept/dismiss", json={"reason": "obsolete"}, headers=AUTH)
    again = client.post("/api/ideas/kept/dismiss", json={"reason": "obsolete"}, headers=AUTH)
    assert again.status_code == 400
    assert "not open" in again.json()["error"]


def test_a_dismissal_must_be_a_json_request(project: Project, client: TestClient) -> None:
    open_idea(project, "Guarded", **FULL)
    plain = client.post(
        "/api/ideas/guarded/dismiss",
        content='{"reason": "obsolete"}',
        headers={**AUTH, "content-type": "text/plain"},
    )
    assert plain.status_code == 415
    assert groups(client) == {"ready": ["guarded"]}


def test_the_backlog_route_is_gone(client: TestClient) -> None:
    assert client.get("/api/backlog", params={"effort": "alpha", "id": "x"}).status_code == 404
    assert client.post("/api/backlog", json={"id": "x", "action": "dismiss"}).status_code in (
        404,
        405,
    )
    assert "/api/backlog" not in client.get("/openapi.json").json()["paths"]


def milestone_origins(client: TestClient) -> dict[str, list[dict[str, str]]]:
    efforts = client.get("/api/snapshot").json()["efforts"]
    return {m["subject"]: m["origins"] for e in efforts for m in e["milestones"]}


def phase_origins(client: TestClient, phase: str) -> list[dict[str, str]]:
    response = client.get("/api/phase", params={"effort": "alpha", "phase": phase})
    assert response.status_code == 200, response.text
    return response.json()["detail"]["origins"]


def test_a_phase_shows_the_idea_it_came_from(project: Project, client: TestClient) -> None:
    seed_phase_work(project)
    open_idea(project, "Phase source", **FULL)
    idea.promote(project, "phase-source", phase="p1")
    assert phase_origins(client, "p1") == [
        {"kind": "idea", "title": "Phase source", "href": "#/ideas/phase-source"}
    ]
    assert phase_origins(client, "p2") == []


def test_a_milestone_and_each_of_its_phases_show_the_idea(
    project: Project, client: TestClient
) -> None:
    seed_phase_work(project)
    open_idea(project, "Milestone source", **FULL)
    idea.promote(project, "milestone-source", milestone="m1")
    expected = [{"kind": "idea", "title": "Milestone source", "href": "#/ideas/milestone-source"}]
    assert milestone_origins(client) == {"m1": expected}
    assert phase_origins(client, "p2") == expected
    assert phase_origins(client, "p1") == []


def test_a_phase_with_its_own_idea_shows_that_idea_and_the_milestone_idea(
    project: Project, client: TestClient
) -> None:
    seed_phase_work(project)
    open_idea(project, "Milestone source", **FULL)
    open_idea(project, "Phase source", **FULL)
    idea.promote(project, "milestone-source", milestone="m1")
    idea.promote(project, "phase-source", phase="p2")
    assert [origin["href"] for origin in phase_origins(client, "p2")] == [
        "#/ideas/milestone-source",
        "#/ideas/phase-source",
    ]
    assert [origin["href"] for origin in milestone_origins(client)["m1"]] == [
        "#/ideas/milestone-source"
    ]
