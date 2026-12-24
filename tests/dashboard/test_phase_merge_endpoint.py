from __future__ import annotations

import os
import signal
import sys
import time

import pytest
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from orchestra.canon.project import Project
from orchestra.tools import CliTool, Git
from tests.dashboard import test_phase_review_endpoint
from tests.dashboard.test_blueprint_read_models import _worktree
from tests.dashboard.test_phase_review_endpoint import EFFORT, PHASE

review_project = test_phase_review_endpoint.review_project
merge_project = test_phase_review_endpoint.planned

PATH = "/api/phase/merge"
LOCAL = "http://localhost"
TAILNET = "https://dashboard.example.ts.net"
BODY = {"effort": EFFORT, "phase": PHASE, "head": "a" * 40, "action": "merge"}


def _client(project: Project, origin: str = LOCAL) -> TestClient:
    return TestClient(create_app(project), base_url=origin, client=("127.0.0.1", 12345))


@pytest.mark.parametrize(
    ("origin", "headers", "status"),
    [
        (LOCAL, {"Origin": "http://elsewhere"}, 403),
        (LOCAL, {"Origin": LOCAL, "Content-Type": "text/plain"}, 415),
        (LOCAL, {"Origin": LOCAL, "X-Forwarded-For": "100.1.2.3"}, 403),
        (TAILNET, {"Origin": TAILNET}, 403),
        (TAILNET, {"Origin": TAILNET, "Tailscale-User-Login": "other@example.com"}, 403),
    ],
)
def test_merge_checks_headers_before_parsing_json(
    merge_project: Project,
    origin: str,
    headers: dict[str, str],
    status: int,
) -> None:
    (merge_project.project_root / "orchestra.local.toml").write_text(
        '[dashboard]\nmerge_users = ["reviewer@example.com"]\n'
    )
    response = _client(merge_project, origin).post(
        PATH, content="invalid", headers={"Content-Type": "application/json", **headers}
    )
    assert response.status_code == status, response.text


@pytest.mark.parametrize("action", ["merge", "cancel"])
def test_merge_launches_the_command_for_an_allowed_login(
    merge_project: Project,
    monkeypatch: pytest.MonkeyPatch,
    action: str,
) -> None:
    (merge_project.project_root / "orchestra.local.toml").write_text(
        '[dashboard]\nmerge_users = ["reviewer@example.com"]\n'
    )
    monkeypatch.setenv("INVOCATION_ID", "service")
    original = CliTool.start_process
    seen: list[list[str]] = []

    def launch(tool: CliTool, command: list[str], **kwargs: object) -> object:
        seen.append(command)
        return original(tool, [sys.executable, "-c", "raise SystemExit(0)"])

    monkeypatch.setattr(CliTool, "start_process", launch)
    body = {**BODY, "action": action}
    response = _client(merge_project, TAILNET).post(
        PATH, json=body, headers={"Origin": TAILNET, "Tailscale-User-Login": "reviewer@example.com"}
    )
    assert response.status_code == 200, response.text
    assert seen == [
        [
            "systemd-run",
            "--user",
            "--collect",
            "--scope",
            "--quiet",
            "--",
            sys.executable,
            "-m",
            "orchestra.cli",
            "deliver",
            "merge",
            "--cwd",
            str(merge_project.project_root),
            "--head",
            BODY["head"],
            *(["--cancel"] if action == "cancel" else []),
            "--",
            PHASE,
        ]
    ]


def test_merge_returns_the_command_refusal(
    merge_project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message = "stale head"
    monkeypatch.setattr(
        "dashboard.backend.server.merge_action.merge_command",
        lambda *_: [
            sys.executable,
            "-c",
            f"import sys; print({message!r}, file=sys.stderr); sys.exit(2)",
        ],
    )
    response = _client(merge_project).post(PATH, json=BODY, headers={"Origin": LOCAL})
    assert response.status_code == 409, response.text
    assert response.json() == {"error": message}


def test_merge_refuses_when_the_worktree_is_missing(
    merge_project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("INVOCATION_ID", raising=False)
    Git(merge_project.project_root).text("worktree", "remove", str(_worktree(merge_project)))
    response = _client(merge_project).post(PATH, json=BODY, headers={"Origin": LOCAL})
    assert response.status_code == 409, response.text
    assert "phase worktree" in response.json()["error"]
    assert "is missing" in response.json()["error"]


def test_merge_command_survives_the_dashboard_process(merge_project: Project) -> None:
    started = merge_project.project_root / "started"
    completed = merge_project.project_root / "completed"
    release = merge_project.project_root / "release"
    command = """
import sys, time
from pathlib import Path

started, completed, release = map(Path, sys.argv[1:])
started.touch()
for _ in range(200):
    if release.exists():
        completed.touch()
        break
    time.sleep(0.05)
"""
    parent = """
import sys
from pathlib import Path
from fastapi.testclient import TestClient
from dashboard.backend.server import merge_action
from dashboard.backend.server.app import create_app
from orchestra.canon.project import open_store

project = open_store(Path(sys.argv[1]))
merge_action.merge_command = lambda *_: [sys.executable, "-c", sys.argv[2], *sys.argv[3:]]
client = TestClient(create_app(project), base_url="http://localhost", client=("127.0.0.1", 12345))
client.post("/api/phase/merge", headers={"Origin": "http://localhost"},
            json={"effort": "alpha", "phase": "p1", "head": "a" * 40, "action": "merge"})
"""
    handle = CliTool(merge_project.project_root).start_process(
        [
            sys.executable,
            "-c",
            parent,
            str(merge_project.project_root),
            command,
            str(started),
            str(completed),
            str(release),
        ]
    )
    try:
        deadline = time.monotonic() + 5
        while not started.exists() and handle.returncode is None and time.monotonic() < deadline:
            time.sleep(0.02)
        assert started.exists()
        os.killpg(handle.pid, signal.SIGKILL)
        handle.wait(timeout=5)
    finally:
        release.touch()
        if handle.returncode is None:
            handle.kill_group()
            handle.wait(timeout=5)
    deadline = time.monotonic() + 5
    while not completed.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    assert completed.exists()
