from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from canon_support import REPO, create, make_project

from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject
from orchestra.conductor.tasks import wave

PHASE = "ph"
EFFORT = "ef"
PHASE_BODY = (
    "## Problem\n\np\n\n## Requirements\n\nR1: It works.\n\n## Approach\n\na\n\n"
    "## Exit criteria\n\ne\n\n"
    "## Landing\n\nbranch: phase/ph\nworktree: <repo>/.worktrees/ph\nbase: main\n"
)
EVIDENCE = {
    "subject": "a",
    "kind": "deliver",
    "result": "pass",
    "verdict": "pass",
    "evidence": "ran the acceptance",
}


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True)


def _world(tmp_path: Path, *, verified: bool) -> Project:
    project = make_project(tmp_path)
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "base.txt").write_text("base\n")
    _git(tmp_path, "add", "base.txt")
    _git(tmp_path, "commit", "-qm", "base")
    _git(tmp_path, "branch", "-M", "main")
    create(project, "score:effort", EFFORT, {"goal": "g", "kind": "deliver"})
    create(
        project,
        "score:phase",
        PHASE,
        {"title": "Ph", "ordinal": 1, "effort": EFFORT, "weight": "light"},
        PHASE_BODY,
    )
    _git(tmp_path, "branch", f"phase/{PHASE}", "main")
    (tmp_path / ".worktrees").mkdir()
    _git(tmp_path, "worktree", "add", "-q", str(tmp_path / ".worktrees" / PHASE), f"phase/{PHASE}")
    create(
        project,
        "score:work-item",
        "a",
        {
            "title": "a",
            "phase": PHASE,
            "kind": "deliver",
            "assignee": "",
            "effort": EFFORT,
            "executor": "inline",
            "requirements": ["R1"],
        },
        "## Description\n\nR1: It works.\n\n## Approach\n\nDo it.",
    )
    wave.start(project, tmp_path, PHASE)
    if verified:
        item = project.resolve("score:work-item", "a")
        root = Path(str(item["payload"].get("write_root") or tmp_path))
        revision = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
        create(
            project,
            "tuner:check-run",
            "a",
            {
                "criterion_id": "R1",
                "revision": revision,
                "result": "pass",
                "effort": EFFORT,
                "phase": PHASE,
                "method": "check",
                "signed_by": "",
            },
        )
    return project


def _orchestra(cwd: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, PYTHONPATH=str(REPO))
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", *argv],
        capture_output=True,
        text=True,
        cwd=cwd,
        env=env,
    )


def _task_land(repo: Path) -> JsonObject:
    evidence = repo / "evidence.json"
    evidence.write_text(json.dumps(EVIDENCE))
    result = _orchestra(repo, "task", "land", "a", "--evidence", str(evidence), "--json")
    assert result.returncode in (0, 1), result.stderr
    landed: JsonObject = json.loads(result.stdout)
    return landed


def test_task_land_approves_verified_check_acceptance(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _world(repo, verified=True)

    landed = _task_land(repo)

    assert landed["state"] == "done"
    assert landed["reasons"] == []


def test_task_land_refuses_tdd_without_red_run(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _world(repo, verified=False)

    landed = _task_land(repo)

    assert landed["state"] == "in_progress"
    assert landed["reasons"] == ["requirements not verified: R1"]
