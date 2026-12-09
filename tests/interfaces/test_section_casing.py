from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient
from helpers import generic_body, schema_defs

from dashboard.backend.server.app import create_app
from interfaces.interfaces_support import build_store, run_cli
from orchestra.canon.project import Project, open_store
from orchestra.canon.sections import body_section, body_section_ci

PHASE_BODY = (
    "## Problem\n\nP\n\n## Approach\n\nA\n\n## Exit criteria\n\nE\n\n"
    "## REQUIREMENTS\n\nR1: heading case does not matter.\n\n## Requirements\n\nR1: stored text.\n"
)
PROOF_BODY = (
    "## SUMMARY\n\nfirst.\n\n## Summary\n\nstored.\n\n"
    "## Verified (Block)\n\nm\n\n## Surface (Human Eyes)\n\nnone\n\n## Advisory\nnone\n\n## Diff\n\n1\n"
)


def _create(
    root: Path, record_type: str, subject: str, payload: dict[str, object], body: str = ""
) -> None:
    args = ["create", "--type", record_type, "--subject", subject, "--payload", json.dumps(payload)]
    text = body or generic_body(schema_defs()[record_type])
    if text:
        args.extend(["--body", text])
    result = run_cli(*args, root=root)
    assert result.returncode == 0, result.stdout + result.stderr


def _seed(root: Path) -> str:
    _create(root, "score:effort", "alpha", {"goal": "ship alpha", "kind": "deliver"})
    _create(
        root,
        "score:phase",
        "p-one",
        {"title": "first phase", "ordinal": 1, "effort": "alpha", "weight": "light"},
        PHASE_BODY,
    )
    _create(
        root,
        "score:work-item",
        "t-one",
        {
            "title": "first task",
            "phase": "p-one",
            "kind": "deliver",
            "assignee": "",
            "effort": "alpha",
            "requirements": ["R1"],
        },
    )
    task = json.loads(run_cli("list", "--type", "score:work-item", root=root).stdout)["records"][0]
    _create(
        root,
        "conductor:proof-packet",
        "p-one",
        {
            "phase": "p-one",
            "effort": "alpha",
            "revision": "abc",
            "base": "main",
            "kind": "claims",
        },
        PROOF_BODY,
    )
    return task["id"]


@pytest.fixture(scope="module")
def served() -> Iterator[tuple[TestClient, str]]:
    root = build_store()
    try:
        task_id = _seed(root)
        project: Project = open_store(root)
        yield TestClient(create_app(project), raise_server_exceptions=False), task_id
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_body_section_ci_matches_heading_in_any_case() -> None:
    body = "## ORIENTATION\n\nfirst\n\n## other\n\nsecond\n"
    assert body_section_ci(body, "Orientation") == "first"
    assert body_section(body, "Orientation") == ""


def test_task_route_has_no_assignment_work(served: tuple[TestClient, str]) -> None:
    client, task_id = served
    response = client.get("/api/task", params={"id": task_id})
    assert response.status_code == 200
    assert response.json()["detail"]["agent_work"] == []


def test_phase_route_lists_proof_sections_as_stored(served: tuple[TestClient, str]) -> None:
    client, _task_id = served
    response = client.get("/api/phase", params={"effort": "alpha", "phase": "p-one"})
    assert response.status_code == 200
    sections = response.json()["detail"]["proof"]["sections"]
    assert [section["title"] for section in sections] == [
        "SUMMARY",
        "Summary",
        "Verified (Block)",
        "Surface (Human Eyes)",
        "Advisory",
        "Diff",
    ]


def test_requirement_route_reads_requirements_in_any_case(
    served: tuple[TestClient, str],
) -> None:
    client, _task_id = served
    response = client.get(
        "/api/requirement", params={"effort": "alpha", "phase": "p-one", "id": "R1"}
    )
    assert response.status_code == 200
    assert response.json()["detail"]["text"] == "heading case does not matter."
