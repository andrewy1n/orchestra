from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from canon_support import make_project
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from dashboard.dev.app import create_fixture_app
from orchestra.canon.project import Project
from orchestra.conductor.dev.paths import environment_dir, environment_id
from orchestra.conductor.dev.store import write_metadata
from orchestra.tools.git import Git

LOCAL = "http://localhost"
GET_HEADERS = {"Sec-Fetch-Site": "same-origin"}
POST_HEADERS = {"Origin": LOCAL, "Content-Type": "application/json"}

SERVE = """\
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, format, *args):
        print("password=super-secret", flush=True)

ThreadingHTTPServer(
    (os.environ["ORCHESTRA_DEV_HOST"], int(os.environ["ORCHESTRA_DEV_PORT"])),
    Handler,
).serve_forever()
"""

DEV_CONFIG = """\
[verify.unit]
runner = ["true", "{tests}", "{report}"]

[dev]
idle_timeout = 1800
seed = "demo"
preview = "web"

[dev.services.web]
argv = ["python3", "serve.py"]
cwd = "."
depends_on = []
readiness = "http"
"""


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True)


def _client(project: Project, *, controls: bool = True) -> TestClient:
    return TestClient(
        create_app(project, environment_controls=controls),
        base_url=LOCAL,
        client=("127.0.0.1", 12345),
    )


def _phase_body(root: Path, phase: str) -> str:
    return (
        "## Problem\n\nShip it.\n\n## Approach\n\nKeep it.\n\n"
        "## Exit criteria\n\nDone.\n\n## Requirements\n\nR1: works.\n\n"
        f"## Landing\n\nbranch: phase/{phase}\nworktree: {root}/.worktrees/{phase}\nbase: main\n"
    )


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    monkeypatch.delenv("CANON_STORE", raising=False)
    project = make_project(tmp_path / "repo")
    root = project.project_root
    (root / "orchestra.toml").write_text(DEV_CONFIG, encoding="utf-8")
    (root / "serve.py").write_text(SERVE, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "dev policy")
    project.create(
        record_type="score:effort",
        subject="alpha",
        payload={"goal": "ship", "kind": "deliver"},
    )
    project.create(
        record_type="score:phase",
        subject="p-one",
        payload={"title": "Phase one", "ordinal": 1, "effort": "alpha"},
        body=_phase_body(root, "p-one"),
    )
    phase = next(record for record in project.records() if record["subject"] == "p-one")
    project.update(
        phase["id"],
        record_type="score:phase",
        transition="in_progress",
        expected_revision=phase["revision"],
    )
    tree = root / ".worktrees" / "p-one"
    Git(root).create_branch("phase/p-one", "HEAD")
    Git(root).add_worktree(tree, "phase/p-one")
    (tree / "serve.py").write_text(SERVE, encoding="utf-8")
    project.create(
        record_type="score:work-item",
        subject="t-one",
        payload={
            "title": "Task one",
            "phase": "p-one",
            "kind": "deliver",
            "assignee": "",
            "effort": "alpha",
            "requirements": ["R1"],
        },
        body="## Description\n\nDo the task.\n",
    )
    task_tree = root / ".worktrees" / "p-one--t-one"
    Git(root).create_branch("task/p-one/t-one", "HEAD")
    Git(root).add_worktree(task_tree, "task/p-one/t-one")
    return project


def _listed(client: TestClient) -> dict[str, object]:
    response = client.get("/api/environments", headers=GET_HEADERS)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert isinstance(payload, dict)
    return payload


def _phase_row(payload: dict[str, object]) -> dict[str, object]:
    rows = payload["environments"]
    assert isinstance(rows, list)
    match = next(
        row
        for row in rows
        if isinstance(row, dict) and row.get("phase") == "p-one" and not row.get("task")
    )
    return match


def test_lists_primary_phase_and_task_worktrees(world: Project) -> None:
    payload = _listed(_client(world))
    rows = payload["environments"]
    assert isinstance(rows, list)
    kinds = {row["kind"] for row in rows if isinstance(row, dict)}
    assert {"primary", "phase", "task"} <= kinds
    phase = _phase_row(payload)
    assert phase["availability"] == "available"
    assert phase["actions"] == ["start"]
    assert phase["owner_class"] == "none"
    task = next(row for row in rows if isinstance(row, dict) and row.get("task") == "t-one")
    assert task["actions"] == []
    primary = next(row for row in rows if isinstance(row, dict) and row.get("kind") == "primary")
    assert primary["actions"] == []


def test_reads_do_not_renew_idle_or_write_canon(world: Project) -> None:
    client = _client(world)
    phase = _phase_row(_listed(client))
    token = world.change_token()
    started = client.post(
        f"/api/environments/{phase['id']}/actions",
        headers=POST_HEADERS,
        json={
            "action": "start",
            "generation": phase["generation"],
            "policy_revision": _listed(client)["policy_revision"],
        },
    )
    assert started.status_code == 200, started.text
    tree = Path(str(phase["worktree"]))
    metadata_path = environment_dir(tree) / "metadata.json"
    before = metadata_path.read_text(encoding="utf-8")
    listed = _listed(client)
    logs = client.get(
        f"/api/environments/{phase['id']}/logs",
        headers=GET_HEADERS,
        params={"service": "web"},
    )
    assert logs.status_code == 200, logs.text
    assert "super-secret" not in logs.text
    assert "[redacted]" in logs.text
    assert "metadata.json" not in logs.text
    after = metadata_path.read_text(encoding="utf-8")
    assert after == before
    assert world.change_token() == token
    stopped = client.post(
        f"/api/environments/{phase['id']}/actions",
        headers=POST_HEADERS,
        json={
            "action": "stop",
            "generation": started.json()["generation"],
            "policy_revision": listed["policy_revision"],
            "confirm": True,
        },
    )
    assert stopped.status_code == 200, stopped.text


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({}, 403),
        ({"Sec-Fetch-Site": "cross-site"}, 403),
        ({"Sec-Fetch-Site": "same-origin", "Origin": "http://elsewhere"}, 403),
        ({"Sec-Fetch-Site": "same-origin", "X-Forwarded-For": "100.1.2.3"}, 403),
        ({"Sec-Fetch-Site": "same-origin", "Forwarded": "for=127.0.0.1"}, 403),
        ({"Sec-Fetch-Site": "same-origin", "Tailscale-User-Login": "reviewer@example.com"}, 403),
    ],
)
def test_list_rejects_untrusted_headers(
    world: Project, headers: dict[str, str], status: int
) -> None:
    response = _client(world).get("/api/environments", headers=headers)
    assert response.status_code == status


def test_remote_peer_and_host_are_forbidden(world: Project) -> None:
    remote = TestClient(
        create_app(world),
        base_url="http://dashboard.example",
        client=("8.8.8.8", 12345),
    )
    response = remote.get("/api/environments", headers=GET_HEADERS)
    assert response.status_code == 403


def test_post_requires_origin_and_json(world: Project) -> None:
    client = _client(world)
    phase = _phase_row(_listed(client))
    missing_origin = client.post(
        f"/api/environments/{phase['id']}/actions",
        headers={"Content-Type": "application/json"},
        json={"action": "start", "generation": phase["generation"], "policy_revision": "x"},
    )
    assert missing_origin.status_code == 403
    wrong_type = client.post(
        f"/api/environments/{phase['id']}/actions",
        headers={"Origin": LOCAL, "Content-Type": "text/plain"},
        content="{}",
    )
    assert wrong_type.status_code == 415


def test_stale_generation_and_policy_are_conflicts(world: Project) -> None:
    client = _client(world)
    payload = _listed(client)
    phase = _phase_row(payload)
    stale = client.post(
        f"/api/environments/{phase['id']}/actions",
        headers=POST_HEADERS,
        json={
            "action": "start",
            "generation": "stale",
            "policy_revision": payload["policy_revision"],
        },
    )
    assert stale.status_code == 409
    policy = client.post(
        f"/api/environments/{phase['id']}/actions",
        headers=POST_HEADERS,
        json={
            "action": "start",
            "generation": phase["generation"],
            "policy_revision": "changed",
        },
    )
    assert policy.status_code == 409


def test_dirty_policy_is_ignored(world: Project) -> None:
    root = world.project_root
    (root / "orchestra.toml").write_text('[verify.unit]\nrunner = ["true"]\n', encoding="utf-8")
    payload = _listed(_client(world))
    assert payload["policy"] == "trusted"
    phase = _phase_row(payload)
    assert phase["availability"] == "available"


def test_missing_trusted_policy_has_no_controls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    project = make_project(tmp_path / "repo")
    payload = _listed(_client(project))
    assert payload["policy"] == "missing"
    rows = payload["environments"]
    assert isinstance(rows, list)
    assert rows
    assert all(isinstance(row, dict) and row["actions"] == [] for row in rows)


def test_job_owned_environment_is_read_only(world: Project) -> None:
    client = _client(world)
    phase = _phase_row(_listed(client))
    tree = Path(str(phase["worktree"]))
    root = environment_dir(tree)
    root.mkdir(parents=True)
    write_metadata(
        root,
        {
            "environment_id": environment_id(tree),
            "worktree": str(tree),
            "owner": "job:abc",
            "seed": "demo",
            "state": "healthy",
            "generation": "jobgen",
            "preview_url": "http://127.0.0.1:9",
            "services": {},
            "unresolved": [],
        },
    )
    listed = _phase_row(_listed(client))
    assert listed["owner_class"] == "job"
    assert listed["actions"] == []
    denied = client.post(
        f"/api/environments/{listed['id']}/actions",
        headers=POST_HEADERS,
        json={
            "action": "stop",
            "generation": listed["generation"],
            "policy_revision": _listed(client)["policy_revision"],
            "confirm": True,
        },
    )
    assert denied.status_code == 403


def test_replaced_worktree_is_unavailable(world: Project) -> None:
    client = _client(world)
    phase = _phase_row(_listed(client))
    tree = Path(str(phase["worktree"]))
    moved = tree.with_name("p-one-old")
    tree.rename(moved)
    tree.mkdir()
    listed = _phase_row(_listed(client))
    assert listed["availability"] in {"replaced", "unavailable", "unknown", "removed"}
    assert listed["actions"] == []


def test_foreign_project_entries_are_not_listed(world: Project, tmp_path: Path) -> None:
    other = make_project(tmp_path / "other")
    payload = _listed(_client(world))
    rows = payload["environments"]
    assert isinstance(rows, list)
    assert all(
        str(other.project_root) not in str(row.get("worktree"))
        for row in rows
        if isinstance(row, dict)
    )


def test_fixture_controls_default_off(world: Project) -> None:
    client = TestClient(
        create_fixture_app(world),
        base_url=LOCAL,
        client=("127.0.0.1", 12345),
    )
    phase = _phase_row(_listed(client))
    denied = client.post(
        f"/api/environments/{phase['id']}/actions",
        headers=POST_HEADERS,
        json={
            "action": "start",
            "generation": phase["generation"],
            "policy_revision": _listed(client)["policy_revision"],
        },
    )
    assert denied.status_code == 403


def test_fixture_app_leaves_production_review_unpatched(world: Project) -> None:
    create_fixture_app(world)
    response = _client(world).get(
        "/api/phase/review",
        params={"effort": "alpha", "phase": "p-one"},
    )
    assert response.status_code == 404, response.text


def test_stop_requires_confirmation(world: Project) -> None:
    client = _client(world)
    payload = _listed(client)
    phase = _phase_row(payload)
    started = client.post(
        f"/api/environments/{phase['id']}/actions",
        headers=POST_HEADERS,
        json={
            "action": "start",
            "generation": phase["generation"],
            "policy_revision": payload["policy_revision"],
        },
    )
    assert started.status_code == 200, started.text
    denied = client.post(
        f"/api/environments/{phase['id']}/actions",
        headers=POST_HEADERS,
        json={
            "action": "stop",
            "generation": started.json()["generation"],
            "policy_revision": payload["policy_revision"],
        },
    )
    assert denied.status_code == 400
    stopped = client.post(
        f"/api/environments/{phase['id']}/actions",
        headers=POST_HEADERS,
        json={
            "action": "stop",
            "generation": started.json()["generation"],
            "policy_revision": payload["policy_revision"],
            "confirm": True,
        },
    )
    assert stopped.status_code == 200, stopped.text


def test_logs_reject_missing_fetch_site(world: Project) -> None:
    client = _client(world)
    phase = _phase_row(_listed(client))
    response = client.get(f"/api/environments/{phase['id']}/logs")
    assert response.status_code == 403


def test_post_rejects_tailscale_identity(world: Project) -> None:
    client = _client(world)
    payload = _listed(client)
    phase = _phase_row(payload)
    response = client.post(
        f"/api/environments/{phase['id']}/actions",
        headers={**POST_HEADERS, "Tailscale-User-Login": "reviewer@example.com"},
        json={
            "action": "start",
            "generation": phase["generation"],
            "policy_revision": payload["policy_revision"],
        },
    )
    assert response.status_code == 403


def test_restart_is_rejected_when_stopped(world: Project) -> None:
    client = _client(world)
    payload = _listed(client)
    phase = _phase_row(payload)
    response = client.post(
        f"/api/environments/{phase['id']}/actions",
        headers=POST_HEADERS,
        json={
            "action": "restart",
            "generation": phase["generation"],
            "policy_revision": payload["policy_revision"],
        },
    )
    assert response.status_code == 409
    listed = _phase_row(_listed(client))
    assert listed["state"] == "stopped"
    assert listed["actions"] == ["start"]


def test_stop_keeps_dataset_and_discloses_it(world: Project) -> None:
    client = _client(world)
    payload = _listed(client)
    phase = _phase_row(payload)
    started = client.post(
        f"/api/environments/{phase['id']}/actions",
        headers=POST_HEADERS,
        json={
            "action": "start",
            "generation": phase["generation"],
            "policy_revision": payload["policy_revision"],
        },
    )
    assert started.status_code == 200, started.text
    listed = _phase_row(_listed(client))
    assert listed["stop_disclosure"] == (
        "Stopping services keeps disposable environment data in this worktree."
    )
    marker = environment_dir(Path(str(listed["worktree"]))) / "data" / "keep.txt"
    marker.write_text("kept", encoding="utf-8")
    stopped = client.post(
        f"/api/environments/{listed['id']}/actions",
        headers=POST_HEADERS,
        json={
            "action": "stop",
            "generation": listed["generation"],
            "policy_revision": payload["policy_revision"],
            "confirm": True,
        },
    )
    assert stopped.status_code == 200, stopped.text
    assert marker.read_text(encoding="utf-8") == "kept"


def test_lists_detached_worktrees(world: Project) -> None:
    tree = world.project_root / ".worktrees" / "detached-one"
    Git(world.project_root).add_detached_worktree(tree, "HEAD")
    rows = _listed(_client(world))["environments"]
    assert isinstance(rows, list)
    detached = next(row for row in rows if isinstance(row, dict) and row.get("kind") == "detached")
    assert detached["worktree"] == str(tree)
    assert detached["actions"] == []


def test_done_phase_is_historical(world: Project) -> None:
    phase = next(record for record in world.records() if record["subject"] == "p-one")
    world.update(
        phase["id"],
        record_type="score:phase",
        transition="done",
        expected_revision=phase["revision"],
    )
    listed = _phase_row(_listed(_client(world)))
    assert listed["current"] is False
    assert listed["actions"] == []


def test_foreign_write_root_is_not_listed(world: Project, tmp_path: Path) -> None:
    foreign = tmp_path / "foreign-tree"
    foreign.mkdir()
    world.create(
        record_type="score:work-item",
        subject="t-foreign",
        payload={
            "title": "Foreign",
            "phase": "p-one",
            "kind": "deliver",
            "assignee": "",
            "effort": "alpha",
            "requirements": ["R1"],
            "write_root": str(foreign),
        },
        body="## Description\n\nDo the task.\n",
    )
    rows = _listed(_client(world))["environments"]
    assert isinstance(rows, list)
    assert all(
        str(foreign) not in str(row.get("worktree")) for row in rows if isinstance(row, dict)
    )


def test_failed_setup_lists_the_recorded_reason(world: Project) -> None:
    client = _client(world)
    phase = _phase_row(_listed(client))
    tree = Path(str(phase["worktree"]))
    (tree / "serve.py").write_text("raise SystemExit('API setup failed')\n", encoding="utf-8")
    started = client.post(
        f"/api/environments/{phase['id']}/actions",
        headers=POST_HEADERS,
        json={
            "action": "start",
            "generation": phase["generation"],
            "policy_revision": _listed(client)["policy_revision"],
        },
    )
    assert started.status_code == 409, started.text
    listed = _phase_row(_listed(client))
    assert listed["state"] == "failed"
    assert listed["reason"]
    assert listed["reason"] != "Setup failed"
    assert "exited" in str(listed["reason"]) or "API setup failed" in str(listed["reason"])


def test_unknown_log_service_is_rejected(world: Project) -> None:
    client = _client(world)
    phase = _phase_row(_listed(client))
    response = client.get(
        f"/api/environments/{phase['id']}/logs",
        headers=GET_HEADERS,
        params={"service": "../secret"},
    )
    assert response.status_code == 404


def test_projects_stay_isolated(
    world: Project, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    other = make_project(tmp_path / "beta")
    (other.project_root / "orchestra.toml").write_text(DEV_CONFIG, encoding="utf-8")
    _git(other.project_root, "add", "-A")
    _git(other.project_root, "commit", "-qm", "dev policy")
    first = _listed(_client(world))
    second = _listed(_client(other))
    first_rows = first["environments"]
    second_rows = second["environments"]
    assert isinstance(first_rows, list)
    assert isinstance(second_rows, list)
    first_paths = {row["worktree"] for row in first_rows if isinstance(row, dict)}
    second_paths = {row["worktree"] for row in second_rows if isinstance(row, dict)}
    assert first_paths.isdisjoint(second_paths)
    _ = os.environ
