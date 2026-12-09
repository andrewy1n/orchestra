from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from canon_support import create, make_project

from orchestra.canon.project import Project
from orchestra.tools import Git

PHASE = "target"
EFFORT = "alpha"
ORCHESTRA = Path(sys.executable).parent / "orchestra"
CONFIG = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{{tests}}", "--junitxml={{report}}"]

[checks.lint]
kind = "static"
command = "echo lint-said-no; test ! -e broken.flag && ! grep -q BROKEN {{files}}"
scope = ["**/*.py"]

[levels.edit]
trigger = "edit"
budget = 60
checks = ["lint"]
"""
SPEC = (
    "## Requirements\n\nR1: Behave as stated.\n\n## Acceptance criteria\n\nnone\n\n"
    "## Constraints\n\nnone\n\n## Non-goals\n\nnone\n\n## Invariants\n\nnone\n\n"
    "## Assumptions\n\nnone"
)


def _orchestra(root: Path, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(ORCHESTRA), *args], cwd=root, input=stdin, capture_output=True, text=True, check=False
    )


def _seed(root: Path) -> Project:
    project = make_project(root)
    (root / "orchestra.toml").write_text(CONFIG.format(), encoding="utf-8")
    create(project, "score:effort", EFFORT, {"goal": "Goal", "kind": "deliver"})
    create(
        project,
        "score:phase",
        PHASE,
        {"title": PHASE, "ordinal": 1, "effort": EFFORT, "weight": "light"},
        "## Problem\n\nGoal.\n\n## Requirements\n\nR1: Behave as stated.\n\n"
        "## Approach\n\nRun the hook.\n\n## Exit criteria\n\nLint feedback returns.\n",
    )
    git = Git(root)
    git.text("config", "user.email", "t@example.com")
    git.text("config", "user.name", "t")
    git.text("add", "-A")
    git.text("commit", "-q", "--allow-empty", "-m", "seed")
    return project


def _payload(host: str, root: Path, edited: Path) -> str:
    if host == "claude":
        return json.dumps({"cwd": str(root), "tool_input": {"file_path": str(edited)}})
    if host == "cursor":
        return json.dumps({"workspace_roots": [str(root)], "tool_input": {"path": str(edited)}})
    return json.dumps({"cwd": str(root), "file": str(edited)})


@pytest.mark.parametrize("host", ["claude", "cursor", "opencode"])
def test_edit_that_breaks_lint_returns_feedback_without_blocking_or_records(
    tmp_path: Path, host: str
) -> None:
    project = _seed(tmp_path)
    edited = tmp_path / "a.py"
    edited.write_text("BROKEN\n", encoding="utf-8")
    before = [record["id"] for record in project.records()]

    done = _orchestra(tmp_path, "hook-edit", f"--{host}", stdin=_payload(host, tmp_path, edited))

    assert done.returncode == 0, done.stderr
    assert "lint-said-no" in done.stdout
    assert "decision" not in done.stdout
    assert [record["id"] for record in project.records()] == before
