from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort

from orchestra.canon.project import Project

REPO = Path(__file__).resolve().parents[2]
LANDING = "\n## Landing\n\nBranch: phase/p1\nBase: main\n"
COMMANDS = [
    pytest.param(("status",), id="status"),
    pytest.param(("status", "--count"), id="status-count"),
    pytest.param(("handoff",), id="handoff"),
    pytest.param(("view", "plan"), id="view-plan"),
    pytest.param(("view", "status"), id="view-status"),
    pytest.param(("view", "verification"), id="view-verification"),
    pytest.param(("view", "roadmap"), id="view-roadmap"),
]


@pytest.fixture(params=["", LANDING], ids=["no-landing", "landing"])
def outside_git(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Project:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    project = make_project(tmp_path / "repo")
    seed_effort(project)
    phase = next(r["id"] for r in project.records() if r["record_type"] == "score:phase")
    sections = project.schemas().types["score:phase"].sections
    body = "\n\n".join(f"## {name}\n\nText." for name in sections)
    project.update(phase, transition="in_progress", body=body + str(request.param))
    shutil.rmtree(project.project_root / ".git")
    return project


@pytest.mark.parametrize("command", COMMANDS)
def test_read_command_works_outside_a_git_repository(
    outside_git: Project, command: tuple[str, ...]
) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "orchestra.cli", *command],
        cwd=outside_git.project_root,
        env={**os.environ, "PYTHONPATH": str(REPO)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
