from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest
from canon_support import write_project_config
from conftest import REPO_ROOT, git, make_git_repo

EFFORT = "workflow-playbook-effort"
PHASE_BODY = (
    "## Problem\n\np\n\n"
    "## Requirements\n\nR1: Preserve the workflow behavior.\n\n"
    "## Approach\n\nUse the reviewed workflow.\n\n"
    "## Exit criteria\n\nVerify the result.\n"
)


def _object(value: object) -> dict[str, object]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise AssertionError("expected a JSON object")
    return {key: item for key, item in value.items() if isinstance(key, str)}


def _string(record: Mapping[str, object], key: str) -> str:
    value = record.get(key)
    if not isinstance(value, str):
        raise AssertionError(f"expected string field {key}")
    return value


class World:
    def __init__(self, root: Path) -> None:
        self.repo = make_git_repo()
        write_project_config(self.repo)
        git(self.repo, "branch", "-M", "main")
        self.env = {
            key: value
            for key, value in os.environ.items()
            if key not in {"ORCHESTRA_STORE", "CANON_STORE", "VIRTUAL_ENV"}
        }
        home = root / "home"
        home.mkdir()
        self.env["HOME"] = str(home)

    def run(self, tool: str, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["uv", "run", "--quiet", "--project", str(REPO_ROOT), tool, *args],
            capture_output=True,
            text=True,
            cwd=self.repo,
            env=self.env,
        )

    def ok(self, tool: str, *args: str) -> str:
        result = self.run(tool, *args)
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    def create(
        self, record_type: str, subject: str, payload: Mapping[str, object], body: str = ""
    ) -> None:
        self.ok(
            "canon",
            "create",
            "--type",
            record_type,
            "--subject",
            subject,
            "--payload",
            json.dumps(payload),
            "--body",
            body,
        )

    def invoke(self, *args: str) -> dict[str, object]:
        return _object(json.loads(self.ok("orchestra", *args)))


@pytest.fixture
def world(tmp_path: Path) -> World:
    result = World(tmp_path)
    result.ok("canon", "init", "--schemas", "score,conductor,tuner,composer")
    result.create("score:effort", EFFORT, {"goal": "Playbooks", "kind": "deliver"})
    result.create(
        "score:phase",
        "phase-one",
        {"title": "Phase one", "ordinal": 1, "effort": EFFORT, "weight": "light"},
        PHASE_BODY,
    )
    result.create(
        "score:phase",
        "phase-two",
        {
            "title": "Phase two",
            "ordinal": 2,
            "effort": EFFORT,
            "weight": "light",
            "depends_on": ["phase-one"],
        },
        PHASE_BODY,
    )
    result.create(
        "score:work-item",
        "task-one",
        {
            "title": "Task one",
            "phase": "phase-one",
            "kind": "deliver",
            "assignee": "",
            "effort": EFFORT,
            "requirements": ["R1"],
        },
        "## Description\n\nImplement R1.",
    )
    return result


def test_phase_playbook_preview_is_read_only_and_start_refuses(world: World) -> None:
    preview = world.invoke("workflow", "preview", EFFORT, "phase-one", "phase", "--json")
    assert preview["phases"] == ["phase-one"]
    before = world.ok("canon", "list", "--type", "score:run")

    refused = world.run(
        "orchestra",
        "workflow",
        "start",
        EFFORT,
        "phase-one",
        "phase",
        "--snapshot-token",
        _string(preview, "snapshot_token"),
        "--json",
    )

    assert refused.returncode != 0
    assert "score:run is retired" in refused.stderr
    assert world.ok("canon", "list", "--type", "score:run") == before


def test_workflow_review_refuses_without_a_step_review(world: World) -> None:
    listed = json.loads(
        world.ok(
            "canon",
            "list",
            "--type",
            "score:phase",
            "--subject",
            "phase-one",
            "--exact-subject",
            "--full",
        )
    )
    phase_id = _string(_object(listed["records"][0]), "id")
    refused = world.run(
        "orchestra",
        "workflow",
        "review",
        "phase-one",
        "spec",
        "--artifact",
        phase_id,
        "--authority",
        "user-approval",
        "--basis",
        "Approved spec.",
        "--json",
    )

    assert refused.returncode != 0
    assert "score:step-review is retired" in refused.stderr
    assert json.loads(world.ok("canon", "list", "--type", "score:step-review"))["records"] == []


def test_deliver_playbook_keeps_external_prerequisite_out_of_scope(world: World) -> None:
    preview = world.invoke("workflow", "preview", EFFORT, "phase-two", "deliver", "--json")
    refused = world.run(
        "orchestra",
        "workflow",
        "start",
        EFFORT,
        "phase-two",
        "deliver",
        "--snapshot-token",
        _string(preview, "snapshot_token"),
        "--json",
    )

    assert preview["phases"] == ["phase-two"]
    assert preview["external_dependencies"] == ["phase-one"]
    assert refused.returncode != 0
    assert "score:run is retired" in refused.stderr
    assert json.loads(world.ok("canon", "list", "--type", "score:run"))["records"] == []
