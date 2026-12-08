from __future__ import annotations

import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest
from canon_support import create, make_project

from orchestra.canon.project import Project
from orchestra.conductor.tasks import execution_cost, wave

PHASE = "cost-phase"
EFFORT = "cost-effort"
LANDING = "\n\n## Landing\n\nbranch: phase/cost-phase\nbase: main\n"
START = datetime(2026, 1, 1, tzinfo=timezone.utc)


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def _repo(tmp_path: Path) -> tuple[Project, Path]:
    project = make_project(tmp_path)
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "base.txt").write_text("base\n")
    _git(tmp_path, "add", "base.txt")
    _git(tmp_path, "commit", "-qm", "base")
    _git(tmp_path, "branch", "-M", "main")
    create(project, "score:effort", EFFORT, {"goal": "Cost", "kind": "deliver"})
    create(
        project,
        "score:phase",
        PHASE,
        {"title": "Execution cost", "ordinal": 1, "effort": EFFORT},
        "## Problem\n\nProblem.\n\n## Approach\n\nApproach.\n\n"
        "## Exit criteria\n\nCriteria." + LANDING,
    )
    _git(tmp_path, "branch", f"phase/{PHASE}", "main")
    worktrees = tmp_path / ".worktrees"
    worktrees.mkdir()
    _git(tmp_path, "worktree", "add", "-q", str(worktrees / PHASE), f"phase/{PHASE}")
    return project, tmp_path


def _item(project: Project, slug: str, **extra: object) -> None:
    create(
        project,
        "score:work-item",
        slug,
        {
            "title": slug,
            "phase": PHASE,
            "kind": "deliver",
            "assignee": "",
            "effort": EFFORT,
            "executor": "inline",
            **extra,
        },
        f"## Description\n\nDo {slug}.\n\n## Approach\n\nJust {slug}.",
    )


def test_wave_start_stores_dispatch_identity_with_assignment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo = _repo(tmp_path)
    _item(project, "task")
    monkeypatch.setattr(execution_cost, "utc_now", lambda: START)

    wave.start(project, repo, PHASE)

    task = project.resolve("score:work-item", "task")
    assert task["lifecycle_state"] == "in_progress"
    assert task["payload"]["assignee"] == "inline"
    assert task["payload"]["write_root"] == str(repo / ".worktrees" / f"{PHASE}--task")
    assert task["payload"].get("dispatch_id")
    assert task["payload"].get("dispatch_started_at") == START.isoformat(timespec="microseconds")
