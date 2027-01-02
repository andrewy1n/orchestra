from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from canon_support import make_project
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from orchestra.canon.project import Project
from orchestra.conductor.dev.paths import AssignedWorktree, environment_dir
from orchestra.conductor.dev.runtime import DevRuntime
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
        self.wfile.write(os.environ.get("ORCHESTRA_DEV_SERVICE", "ok").encode())

    def log_message(self, format, *args):
        print(format % args, flush=True)

ThreadingHTTPServer(
    (os.environ["ORCHESTRA_DEV_HOST"], int(os.environ["ORCHESTRA_DEV_PORT"])),
    Handler,
).serve_forever()
"""

FAIL = """\
raise SystemExit("boom")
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


def _client(project: Project) -> TestClient:
    return TestClient(create_app(project), base_url=LOCAL, client=("127.0.0.1", 12345))


def _body(root: Path, phase: str) -> str:
    return (
        "## Problem\n\nShip it.\n\n## Approach\n\nKeep it.\n\n"
        "## Exit criteria\n\nDone.\n\n## Requirements\n\nR1: works.\n\n"
        f"## Landing\n\nbranch: phase/{phase}\nworktree: {root}/.worktrees/{phase}\nbase: main\n"
    )


def _project(tmp_path: Path, name: str, serve: str = SERVE) -> tuple[Project, Path]:
    project = make_project(tmp_path / name)
    root = project.project_root
    (root / "orchestra.toml").write_text(DEV_CONFIG, encoding="utf-8")
    (root / "serve.py").write_text(serve, encoding="utf-8")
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
        body=_body(root, "p-one"),
    )
    phase = next(record for record in project.records() if record["subject"] == "p-one")
    project.update(phase["id"], record_type="score:phase", transition="in_progress")
    tree = root / ".worktrees" / "p-one"
    Git(root).create_branch("phase/p-one", "HEAD")
    Git(root).add_worktree(tree, "phase/p-one")
    (tree / "serve.py").write_text(serve, encoding="utf-8")
    return project, tree


def _phase(client: TestClient) -> tuple[dict[str, object], str]:
    listed = client.get("/api/environments", headers=GET_HEADERS)
    assert listed.status_code == 200, listed.text
    payload = listed.json()
    row = next(
        item
        for item in payload["environments"]
        if item.get("kind") == "phase" and item.get("phase") == "p-one"
    )
    return row, payload["policy_revision"]


def _act(
    client: TestClient, row: dict[str, object], revision: str, action: str, confirm: bool = False
):
    return client.post(
        f"/api/environments/{row['id']}/actions",
        headers=POST_HEADERS,
        json={
            "action": action,
            "generation": row["generation"],
            "policy_revision": revision,
            "confirm": confirm,
        },
    )


@pytest.fixture
def state_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    return state


def test_two_phase_worktrees_start_independently(tmp_path: Path, state_home: Path) -> None:
    first, first_tree = _project(tmp_path, "one")
    second, second_tree = _project(tmp_path, "two")
    client_one = _client(first)
    client_two = _client(second)
    row_one, rev_one = _phase(client_one)
    row_two, rev_two = _phase(client_two)
    started_one = _act(client_one, row_one, rev_one, "start")
    started_two = _act(client_two, row_two, rev_two, "start")
    assert started_one.status_code == 200, started_one.text
    assert started_two.status_code == 200, started_two.text
    assert started_one.json()["state"] == "healthy"
    assert started_two.json()["state"] == "healthy"
    marker = environment_dir(first_tree) / "data" / "keep.txt"
    marker.write_text("kept", encoding="utf-8")
    row_one, rev_one = _phase(client_one)
    restarted = _act(client_one, row_one, rev_one, "restart")
    assert restarted.status_code == 200, restarted.text
    assert marker.read_text(encoding="utf-8") == "kept"
    row_two, rev_two = _phase(client_two)
    assert row_two["state"] == "healthy"
    for client in (client_one, client_two):
        row, revision = _phase(client)
        stopped = _act(client, row, revision, "stop", confirm=True)
        assert stopped.status_code == 200, stopped.text
    _ = (state_home, second_tree)


def test_failed_start_reports_cleanup(tmp_path: Path, state_home: Path) -> None:
    project, tree = _project(tmp_path, "fail", FAIL)
    client = _client(project)
    row, revision = _phase(client)
    failed = _act(client, row, revision, "start")
    assert failed.status_code == 409, failed.text
    listed, _revision = _phase(client)
    assert listed["state"] == "failed"
    reason = str(listed.get("reason") or "")
    assert reason
    assert reason not in {"Setup failed", "Environment setup failed"}
    assert "exited" in reason or "boom" in reason or "failed" in reason.lower()
    _ = (state_home, tree)


def test_competing_start_returns_conflict(tmp_path: Path, state_home: Path) -> None:
    project, tree = _project(tmp_path, "race")
    client = _client(project)
    row, revision = _phase(client)
    results: list[int] = []

    def start() -> None:
        response = _act(client, row, revision, "start")
        results.append(response.status_code)

    threads = [threading.Thread(target=start) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)
    assert 200 in results
    assert 409 in results
    row, revision = _phase(client)
    stopped = _act(client, row, revision, "stop", confirm=True)
    assert stopped.status_code == 200, stopped.text
    _ = (state_home, tree)


def test_stop_cancels_a_start(tmp_path: Path, state_home: Path) -> None:
    slow = SERVE.replace(
        "ThreadingHTTPServer(",
        "import time\ntime.sleep(8)\nThreadingHTTPServer(",
    )
    project, tree = _project(tmp_path, "cancel", slow)
    client = _client(project)
    started: list[str] = []

    def start() -> None:
        runtime = DevRuntime(
            tree,
            owner="human",
            confine=True,
            assigned=AssignedWorktree.capture(tree),
        )
        try:
            started.append(runtime.up().state)
        except Exception as error:  # noqa: BLE001 -- the thread hands the error to the test
            started.append(str(error))

    thread = threading.Thread(target=start)
    thread.start()
    deadline = time.time() + 5
    while time.time() < deadline:
        current, _revision = _phase(client)
        if current["state"] == "starting":
            break
        time.sleep(0.05)
    current, revision = _phase(client)
    stopped = _act(client, current, revision, "stop", confirm=True)
    thread.join(timeout=20)
    assert stopped.status_code == 200, stopped.text
    final, _revision = _phase(client)
    assert final["state"] in {"stopped", "failed", "unknown"}
    _ = (state_home, tree, started)
