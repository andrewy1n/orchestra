from __future__ import annotations

import json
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
CHECKOUT_ROOT = "rev-parse --show-toplevel"
COMMON_DIR = "rev-parse --git-common-dir"

Inject = Callable[[str], None]

READ_COMMANDS = [
    pytest.param(("handoff",), id="handoff"),
    pytest.param(("status",), id="status"),
    pytest.param(("view", "plan"), id="view-plan"),
    pytest.param(("view", "status"), id="view-status"),
    pytest.param(("view", "verification"), id="view-verification"),
    pytest.param(("view", "roadmap"), id="view-roadmap"),
    pytest.param(("view", "architecture"), id="view-architecture"),
    pytest.param(("declared-paths", "p1"), id="declared-paths"),
    pytest.param(("store", "path"), id="store-path"),
    pytest.param(("store", "scan"), id="store-scan"),
    pytest.param(("store", "recover-evidence"), id="store-recover-evidence"),
    pytest.param(("store", "run", "--", "list", "--type", "score:phase"), id="store-run-list"),
    pytest.param(("metrics", "phases"), id="metrics-phases"),
]


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    built = make_project(tmp_path / "repo")
    seed_effort(built)
    return built


@pytest.fixture
def global_project(project: Project) -> Project:
    metadata = project.project_root / ".canon"
    data = Path.home() / ".canon" / project.project_root.name
    data.mkdir(parents=True)
    for path in metadata.glob("canon.db*"):
        path.rename(data / path.name)
    (metadata / "store-binding.json").write_text(json.dumps({"store": "global"}), encoding="utf-8")
    return project


@pytest.fixture
def fail_git(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Inject:
    def inject(fragment: str) -> None:
        real = shutil.which("git")
        assert real is not None
        directory = tmp_path / "tools"
        directory.mkdir()
        script = directory / "git"
        script.write_text(
            "#!/bin/sh\n"
            f'case "$*" in *{shlex.quote(fragment)}*) '
            f"echo {shlex.quote(GIT_STDERR)} >&2; exit 128;; esac\n"
            f'exec {shlex.quote(real)} "$@"\n',
            encoding="utf-8",
        )
        script.chmod(0o755)
        monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")

    return inject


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


@pytest.mark.parametrize("args", READ_COMMANDS)
def test_read_command_fails_when_git_cannot_resolve_the_checkout_root(
    project: Project, fail_git: Inject, args: tuple[str, ...]
) -> None:
    fail_git(CHECKOUT_ROOT)

    _assert_git_failure(_orchestra(project.project_root, *args))


@pytest.mark.parametrize("args", READ_COMMANDS)
def test_read_command_fails_when_git_cannot_name_the_global_data_root(
    global_project: Project, fail_git: Inject, args: tuple[str, ...]
) -> None:
    fail_git(COMMON_DIR)

    _assert_git_failure(_orchestra(global_project.project_root, *args))


def test_declared_paths_with_a_pinned_store_fails_when_git_cannot_resolve_the_checkout_root(
    project: Project, fail_git: Inject
) -> None:
    fail_git(CHECKOUT_ROOT)

    _assert_git_failure(
        _orchestra(
            project.project_root, "declared-paths", "p1", "--store", str(project.project_root)
        )
    )


def test_store_ensure_creates_no_store_when_git_cannot_resolve_the_checkout_root(
    project: Project, fail_git: Inject
) -> None:
    nested = project.project_root / "nested"
    nested.mkdir()
    fail_git(CHECKOUT_ROOT)

    result = _orchestra(nested, "store", "ensure")

    _assert_git_failure(result)
    assert not (nested / ".canon").exists()
