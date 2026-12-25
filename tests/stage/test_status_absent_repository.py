from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort

from orchestra.canon.project import Project

REPO = Path(__file__).resolve().parents[2]

STATUS_COMMANDS = [
    pytest.param(("status",), id="status"),
    pytest.param(("status", "--count"), id="status-count"),
]


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True)


def _orchestra(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", *args],
        capture_output=True,
        text=True,
        cwd=cwd,
        env={**os.environ, "PYTHONPATH": str(REPO)},
    )


def _landing_in(gone: Path) -> str:
    return f"## Landing\n\nRepo: {gone}\nBranch: phase/p1\nBase: main\n"


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    built = make_project(tmp_path / "repo")
    _git(built.project_root, "branch", "-M", "main")
    seed_effort(built)
    return built


def _phase_id(project: Project) -> str:
    return next(r["id"] for r in project.records() if r["record_type"] == "score:phase")


def _name_absent_repository(project: Project, gone: Path, *states: str) -> None:
    sections = project.schemas().types["score:phase"].sections
    body = "\n\n".join(f"## {name}\n\nText." for name in sections)
    first, *rest = states
    project.update(_phase_id(project), transition=first, body=f"{body}\n\n{_landing_in(gone)}")
    for state in rest:
        project.update(_phase_id(project), transition=state)


@pytest.mark.parametrize("args", STATUS_COMMANDS)
@pytest.mark.parametrize(
    "states",
    [
        pytest.param(("in_progress",), id="open-phase"),
        pytest.param(("in_progress", "done"), id="done-phase"),
    ],
)
def test_status_succeeds_when_a_phase_names_an_absent_repository(
    project: Project, tmp_path: Path, args: tuple[str, ...], states: tuple[str, ...]
) -> None:
    gone = tmp_path / "removed-checkout"
    assert not gone.exists()
    _name_absent_repository(project, gone, *states)

    result = _orchestra(project.project_root, *args)

    assert result.returncode == 0, result.stdout + result.stderr
    assert "Traceback" not in result.stderr
    assert result.stdout.strip()


def test_status_prints_one_line_for_each_open_effort_with_an_absent_repository(
    project: Project, tmp_path: Path
) -> None:
    _name_absent_repository(project, tmp_path / "removed-checkout", "in_progress", "done")

    result = _orchestra(project.project_root, "status")

    assert result.returncode == 0, result.stdout + result.stderr
    assert len(result.stdout.strip().splitlines()) == 1
