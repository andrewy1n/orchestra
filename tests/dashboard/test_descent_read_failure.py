"""Dashboard reads name a failed sign-off descent git read."""

from __future__ import annotations

from pathlib import Path

from conftest import git
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from orchestra.canon.project import Project, open_store
from orchestra.canon.types import JsonObject
from orchestra.conductor.verification.repair_records import open_repair, sign_off

PHASE_BODY = (
    "## Problem\n\nWrong.\n\n## Approach\n\nFix.\n\n## Exit criteria\n\nRight.\n\n"
    "## Landing\n\nbase: no-such-base\n"
)


def _rev(store: Path) -> str:
    return git(store, "rev-parse", "HEAD").stdout.strip()


def _commit(store: Path, path: str, text: str, message: str) -> None:
    (store / path).write_text(text)
    assert git(store, "add", path).returncode == 0
    assert git(store, "commit", "-qm", message).returncode == 0


def _seed_failed_descent(store: Path) -> Project:
    project = open_store(store)
    project.create(
        record_type="score:effort",
        subject="work",
        payload={"goal": "Fix the workflow", "kind": "deliver"},
    )
    open_repair(
        project,
        "timing",
        title="Timing",
        source="manual",
        observed="Slow.",
        expected="Fast.",
        fields={"effort": "work", "proof": "visual"},
    )
    phase = project.create(
        record_type="score:phase",
        subject="fix",
        payload={"title": "Fix timing", "effort": "work", "ordinal": 1, "repairs": ["timing"]},
        body=PHASE_BODY,
    )
    project.update(phase["id"], transition="in_progress")
    signed = _rev(store)
    _commit(store, "phase.txt", "edited\n", "phase edit")
    head = _rev(store)
    landing: JsonObject = {
        "phase": "fix",
        "effort": "work",
        "number": 7,
        "head_sha": head,
        "url": "https://github.com/o/r/pull/7",
        "result": "success",
    }
    project.create(record_type="conductor:landing", subject="fix", payload=landing)
    sign_off(project, "timing", phase="fix", revision=signed, signed_by="Pat")
    return project


def test_dashboard_reads_name_a_failed_sign_off_descent_git_read(store: Path) -> None:
    client = TestClient(create_app(_seed_failed_descent(store)), raise_server_exceptions=False)
    for path in ("/api/snapshot", "/api/hub", "/api/repairs", "/api/repairs/timing"):
        response = client.get(path)
        assert response.status_code == 500, response.text
        error = response.json()["error"]
        assert "merge-base" in error
        assert "failed:" in error
