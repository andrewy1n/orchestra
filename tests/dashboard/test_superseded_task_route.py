from pathlib import Path

from canon_support import create, make_project, seed_effort
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app


def test_task_route_reads_superseded_work_item(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    seed_effort(project)
    original = create(
        project,
        "score:work-item",
        "task-a",
        {
            "title": "Original",
            "effort": "alpha",
            "phase": "p1",
            "assignee": "",
            "executor": "inline",
        },
    )
    client = TestClient(create_app(project), raise_server_exceptions=False)
    path = f"/api/task?id={original['id']}"
    before = client.get(path)
    assert before.status_code == 200, before.text

    successor = project.supersede(original["id"], payload={"title": "Replacement"})["record"]

    response = client.get(path)
    assert response.status_code == 200, response.text
    assert response.json()["detail"] == {**before.json()["detail"], "status": "superseded"}
    live = client.get(f"/api/task?id={successor['id']}")
    assert live.status_code == 200, live.text
    assert live.json()["detail"]["title"] == "Replacement"
    phase = client.get("/api/phase?effort=alpha&phase=p1")
    assert phase.status_code == 200, phase.text
    assert [task["id"] for task in phase.json()["detail"]["tasks"]] == [successor["id"]]
    assert client.get("/api/task?id=rec-missing").status_code == 404
    missing = "rec-00000000-0000-0000-0000-000000000000"
    assert client.get("/api/task", params={"id": missing}).status_code == 404
