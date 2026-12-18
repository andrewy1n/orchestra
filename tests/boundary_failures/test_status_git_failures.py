from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort

from orchestra.canon.project import Project

REPO = Path(__file__).resolve().parents[2]
GIT_STDERR = "fatal: injected git failure"
BRANCH = "phase/p1"
LANDING = f"## Landing\n\nBranch: {BRANCH}\nBase: main\n"
MAIN_OPERANDS = ("main", "main^{commit}", "refs/heads/main", "refs/heads/main^{commit}")
BRANCH_OPERANDS = (
    BRANCH,
    f"{BRANCH}^{{commit}}",
    f"refs/heads/{BRANCH}",
    f"refs/heads/{BRANCH}^{{commit}}",
)

Inject = Callable[[str, tuple[str, ...]], None]

STATUS_COMMANDS = [
    pytest.param(("status",), id="status"),
    pytest.param(("status", "--count"), id="status-count"),
]


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, text=True)


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    built = make_project(tmp_path / "repo")
    _git(built.project_root, "branch", "-M", "main")
    seed_effort(built)
    return built


@pytest.fixture
def fail_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Inject:
    def inject(command: str, operands: tuple[str, ...]) -> None:
        real = shutil.which("git")
        assert real is not None
        directory = tmp_path / "tools"
        directory.mkdir()
        script = directory / "git"
        matches = "|".join(shlex.quote(operand) for operand in operands)
        script.write_text(
            "#!/bin/sh\n"
            f'if [ "$1" = {shlex.quote(command)} ]; then\n'
            '  for arg in "$@"; do\n'
            f'    case "$arg" in {matches}) echo {shlex.quote(GIT_STDERR)} >&2; exit 128;; esac\n'
            "  done\n"
            "fi\n"
            f'exec {shlex.quote(real)} "$@"\n',
            encoding="utf-8",
        )
        script.chmod(0o755)
        monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")

    return inject


def _phase_id(project: Project) -> str:
    return next(r["id"] for r in project.records() if r["record_type"] == "score:phase")


def _open_phase_without_landing(project: Project) -> None:
    project.update(_phase_id(project), transition="in_progress")


def _open_phase_with_landing(project: Project) -> None:
    sections = project.schemas().types["score:phase"].sections
    body = "\n\n".join(f"## {name}\n\nText." for name in sections)
    project.update(_phase_id(project), transition="in_progress", body=f"{body}\n\n{LANDING}")


def _done_phase_with_landing(project: Project) -> None:
    _open_phase_with_landing(project)
    project.update(_phase_id(project), transition="done")


def _unmerged_branch(root: Path) -> None:
    _git(root, "switch", "-q", "-c", BRANCH)
    _git(root, "commit", "--allow-empty", "-qm", "work")
    _git(root, "switch", "-q", "main")


def _orchestra(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", *args],
        capture_output=True,
        text=True,
        cwd=cwd,
        env={**os.environ, "PYTHONPATH": str(REPO)},
    )


def _assert_git_failure(result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode != 0, result.stdout + result.stderr
    assert GIT_STDERR in result.stderr, result.stderr
    assert "Traceback" not in result.stderr, result.stderr


@pytest.mark.parametrize("args", STATUS_COMMANDS)
def test_status_fails_when_git_cannot_read_main(
    project: Project, fail_git: Inject, args: tuple[str, ...]
) -> None:
    _open_phase_with_landing(project)
    _unmerged_branch(project.project_root)
    fail_git("for-each-ref", MAIN_OPERANDS)

    _assert_git_failure(_orchestra(project.project_root, *args))


@pytest.mark.parametrize("args", STATUS_COMMANDS)
def test_status_fails_when_git_cannot_read_an_open_phase_branch(
    project: Project, fail_git: Inject, args: tuple[str, ...]
) -> None:
    _open_phase_with_landing(project)
    _unmerged_branch(project.project_root)
    fail_git("for-each-ref", BRANCH_OPERANDS)

    _assert_git_failure(_orchestra(project.project_root, *args))


@pytest.mark.parametrize("args", STATUS_COMMANDS)
def test_status_skips_implicit_refs_when_a_phase_has_no_landing_section(
    project: Project, fail_git: Inject, args: tuple[str, ...]
) -> None:
    _open_phase_without_landing(project)
    _unmerged_branch(project.project_root)
    fail_git("for-each-ref", MAIN_OPERANDS + BRANCH_OPERANDS)

    result = _orchestra(project.project_root, *args)

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("args", STATUS_COMMANDS)
def test_status_fails_when_git_cannot_verify_a_landing_branch(
    project: Project, fail_git: Inject, args: tuple[str, ...]
) -> None:
    _done_phase_with_landing(project)
    _unmerged_branch(project.project_root)
    fail_git("for-each-ref", BRANCH_OPERANDS)

    _assert_git_failure(_orchestra(project.project_root, *args))


@pytest.mark.parametrize("args", STATUS_COMMANDS)
@pytest.mark.parametrize(
    "arrange",
    [
        pytest.param(_open_phase_with_landing, id="open-phase"),
        pytest.param(_done_phase_with_landing, id="done-phase"),
    ],
)
def test_status_succeeds_when_a_phase_branch_is_missing(
    project: Project, arrange: Callable[[Project], None], args: tuple[str, ...]
) -> None:
    arrange(project)

    result = _orchestra(project.project_root, *args)

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("args", STATUS_COMMANDS)
def test_status_succeeds_when_main_is_missing_and_a_landing_branch_exists(
    project: Project, args: tuple[str, ...]
) -> None:
    _done_phase_with_landing(project)
    _unmerged_branch(project.project_root)
    _git(project.project_root, "branch", "-M", "main", "trunk")

    result = _orchestra(project.project_root, *args)

    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize("args", STATUS_COMMANDS)
def test_status_succeeds_when_main_and_the_phase_branch_are_missing(
    project: Project, args: tuple[str, ...]
) -> None:
    _open_phase_with_landing(project)
    _git(project.project_root, "branch", "-M", "trunk")

    result = _orchestra(project.project_root, *args)

    assert result.returncode == 0, result.stdout + result.stderr
