from pathlib import Path

from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from orchestra.canon.project import open_store
from orchestra.canon.types import JsonObject
from orchestra.tools import Git

HEAD = "a" * 40


def test_repairs_and_head_bound_sign_off(store: Path) -> None:
    project = open_store(store)
    Git(store).text("config", "user.name", "Dashboard reviewer")
    project.create(
        record_type="score:effort",
        subject="work",
        payload={"goal": "Fix the workflow", "kind": "deliver"},
    )
    for slug in ("timing", "closed"):
        payload: JsonObject = (
            {"title": "Timing", "effort": "work", "source": "manual", "proof": "visual"}
            if slug == "timing"
            else {
                "title": "Closed",
                "effort": "work",
                "source": "manual",
                "resolution": "wont-fix",
                "resolution_reason": "Obsolete workflow",
            }
        )
        project.create(
            record_type="score:repair",
            subject=slug,
            payload=payload,
            body="## Observed\n\nSlow run stops.\n\n## Expected\n\nRun completes.",
        )
    phase = project.create(
        record_type="score:phase",
        subject="fix",
        payload={"title": "Fix timing", "effort": "work", "ordinal": 1, "repairs": ["timing"]},
        body="## Problem\n\nWrong.\n\n## Approach\n\nFix.\n\n## Exit criteria\n\nRight.",
    )
    project.update(phase["id"], transition="in_progress")
    project.create(
        record_type="conductor:landing",
        subject="fix",
        payload={
            "phase": "fix",
            "effort": "work",
            "number": 7,
            "head_sha": HEAD,
            "url": "https://github.com/o/r/pull/7",
            "result": "success",
        },
    )
    project.create(
        record_type="composer:idea",
        subject="timing-idea",
        payload={"phase": "fix", "status": "promoted", "kind": "deliver"},
        body="Report where delivery time goes.",
    )
    client = TestClient(
        create_app(project), base_url="http://localhost", client=("127.0.0.1", 12345)
    )
    groups = client.get("/api/repairs").json()["groups"]
    assert [group["stage"] for group in groups] == [
        "needs-you",
        "needs-repro",
        "ready",
        "fixing",
        "closed",
    ]
    assert groups[0]["repairs"][0]["sign_off_head"] == HEAD
    assert client.get("/api/repairs/closed").json()["stage"] == "closed"
    assert client.get("/api/repairs/missing").status_code == 404
    response = client.get("/api/hub")
    assert response.status_code == 200, response.text
    hub = response.json()
    assert hub["active_phases"][0]["origins"] == [
        {"kind": "repair", "title": "Timing", "href": "#/repairs/timing"},
        {
            "kind": "idea",
            "title": "Report where delivery time goes.",
            "href": "#/ideas/timing-idea",
        },
    ]
    assert any(item["kind"] == "repair-sign-off" for item in hub["needs_you"])
    assert all(item["kind"] != "pr-awaiting-merge" for item in hub["needs_you"])
    detail = client.get("/api/phase", params={"effort": "work", "phase": "fix"}).json()
    assert detail["detail"]["origins"] == hub["active_phases"][0]["origins"]
    endpoint = "/api/repairs/timing/sign-off"
    assert client.post(endpoint, json={"head": HEAD}).status_code == 403
    headers = {"origin": "http://localhost"}
    assert client.post(endpoint, headers=headers, json={"head": "b" * 40}).status_code == 409
    response = client.post(endpoint, headers=headers, json={"head": HEAD})
    assert response.status_code == 200, response.text
    assert client.get("/api/repairs/timing").json()["after"]["signed_by"] == "Dashboard reviewer"
    assert all(
        item["kind"] != "repair-sign-off" for item in client.get("/api/hub").json()["needs_you"]
    )
