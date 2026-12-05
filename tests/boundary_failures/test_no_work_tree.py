from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort

from orchestra.canon.project import Project

REPO = Path(__file__).resolve().parents[2]
LANDING = "\n## Landing\n\nBranch: phase/p1\nBase: main\n"
GIT_STDERR = "fatal: injected git failure"
LAYOUTS = ["git-dir", "git-subdir", "bare-layout-root", "bare-layout-git-dir", "bare-repository"]
READ_COMMANDS = [
    pytest.param(("status",), "alpha: running 0", id="status"),
    pytest.param(("status", "--count"), "0", id="status-count"),
    pytest.param(("handoff",), "Goal of alpha", id="handoff"),
    pytest.param(("view", "plan"), "Phase one", id="view-plan"),
    pytest.param(("view", "status"), "# Project Status", id="view-status"),
    pytest.param(("view", "verification"), "# Project Verification", id="view-verification"),
    pytest.param(("view", "roadmap"), "# Project Roadmap", id="view-roadmap"),
]
ROOT_COMMANDS = [
    pytest.param(("orchestra.cli", "status"), id="status"),
    pytest.param(("orchestra.cli", "handoff"), id="handoff"),
    pytest.param(("orchestra.cli", "view", "plan"), id="view-plan"),
    pytest.param(("orchestra.cli", "store", "path"), id="store-path"),
    pytest.param(("orchestra.cli", "store", "ensure"), id="store-ensure"),
    pytest.param(("orchestra.canon", "list", "--type", "score:phase"), id="canon-list"),
]


@dataclass(frozen=True)
class Place:
    cwd: Path
    root: Path


@pytest.fixture(autouse=True)
def isolated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def _seeded(root: Path) -> Project:
    project = make_project(root)
    seed_effort(project)
    phase = next(r["id"] for r in project.records() if r["record_type"] == "score:phase")
    sections = project.schemas().types["score:phase"].sections
    body = "\n\n".join(f"## {name}\n\nText." for name in sections)
    project.update(phase, transition="in_progress", body=body + LANDING)
    _git(root, "branch", "-M", "main")
    _git(root, "branch", "phase/p1")
    return project


def _to_bare_layout(root: Path) -> None:
    (root / ".git").rename(root / ".bare")
    (root / ".git").write_text("gitdir: ./.bare\n", encoding="utf-8")
    _git(root, "config", "core.bare", "true")


def _to_bare_repository(root: Path) -> None:
    for entry in list((root / ".git").iterdir()):
        entry.rename(root / entry.name)
    (root / ".git").rmdir()
    _git(root, "config", "core.bare", "true")


@pytest.fixture(params=LAYOUTS)
def place(request: pytest.FixtureRequest, tmp_path: Path) -> Place:
    root = tmp_path / "repo"
    _seeded(root)
    layout = str(request.param)
    if layout == "git-dir":
        return Place(root / ".git", root)
    if layout == "git-subdir":
        return Place(root / ".git" / "refs", root)
    if layout == "bare-repository":
        _to_bare_repository(root)
        return Place(root, root)
    _to_bare_layout(root)
    return Place(root if layout == "bare-layout-root" else root / ".bare", root)


def _run(cwd: Path, module: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", module, *args],
        cwd=cwd,
        env={**os.environ, "PYTHONPATH": str(REPO)},
        input="",
        capture_output=True,
        text=True,
        check=False,
    )


def _succeeded(result: subprocess.CompletedProcess[str]) -> str:
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


@pytest.mark.parametrize(("command", "expected"), READ_COMMANDS)
def test_read_command_works_without_a_work_tree(
    place: Place, command: tuple[str, ...], expected: str
) -> None:
    assert expected in _succeeded(_run(place.cwd, "orchestra.cli", *command))


def test_store_path_finds_the_project_store_without_a_work_tree(place: Place) -> None:
    out = _succeeded(_run(place.cwd, "orchestra.cli", "store", "path"))

    assert out.strip() == str(place.root / ".canon")


def test_store_ensure_succeeds_in_the_directory_without_a_work_tree(place: Place) -> None:
    out = _succeeded(_run(place.cwd, "orchestra.cli", "store", "ensure"))

    assert out.strip() == str(place.cwd / ".canon")


@pytest.mark.parametrize(
    "command",
    [
        pytest.param(("list", "--type", "score:phase"), id="list"),
        pytest.param(("validate",), id="validate"),
    ],
)
def test_canon_read_works_without_a_work_tree(place: Place, command: tuple[str, ...]) -> None:
    _succeeded(_run(place.cwd, "orchestra.canon", *command))


@pytest.mark.parametrize("directory", [".git", ".git/refs"])
def test_store_resolution_walks_from_a_git_dir_to_a_parent_store(
    tmp_path: Path, directory: str
) -> None:
    outer = tmp_path / "outer"
    _seeded(outer)
    inner = outer / "inner"
    inner.mkdir()
    _git(inner, "init", "-q")

    out = _succeeded(_run(inner / directory, "orchestra.cli", "store", "path"))

    assert out.strip() == str(outer / ".canon")


def test_land_reaches_its_gate_at_a_bare_layout_root(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _seeded(root)
    (root / "orchestra.toml").write_text(
        (root / "orchestra.toml").read_text(encoding="utf-8") + '[land]\nadapter = "github-pr"\n',
        encoding="utf-8",
    )
    _to_bare_layout(root)

    result = _run(root, "orchestra.cli", "land", "--phase", "p1")

    assert result.returncode == 5, result.stdout + result.stderr
    assert "missing verification-task-done" in result.stderr


def _inject_root_failure(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    real = shutil.which("git")
    assert real is not None
    directory = tmp_path / "tools"
    directory.mkdir()
    script = directory / "git"
    script.write_text(
        "#!/bin/sh\n"
        'if [ "$1 $2" = "rev-parse --show-toplevel" ]; then\n'
        f"  echo {shlex.quote(GIT_STDERR)} >&2; exit 128\n"
        "fi\n"
        f'exec {shlex.quote(real)} "$@"\n',
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")


@pytest.mark.parametrize("command", ROOT_COMMANDS)
def test_a_git_failure_in_root_resolution_still_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: tuple[str, ...]
) -> None:
    root = tmp_path / "repo"
    _seeded(root)
    _inject_root_failure(tmp_path, monkeypatch)

    result = _run(root, *command)

    assert result.returncode != 0, result.stdout + result.stderr
    assert GIT_STDERR in result.stdout + result.stderr
    assert "Traceback" not in result.stderr


@pytest.mark.parametrize("command", ROOT_COMMANDS)
def test_a_broken_git_config_still_fails_without_a_work_tree(
    tmp_path: Path, command: tuple[str, ...]
) -> None:
    root = tmp_path / "repo"
    _seeded(root)
    with (root / ".git" / "config").open("a", encoding="utf-8") as config:
        config.write("[broken\n")

    result = _run(root / ".git", *command)

    assert result.returncode != 0, result.stdout + result.stderr
    assert "fatal: bad config" in result.stdout + result.stderr
    assert "Traceback" not in result.stderr
