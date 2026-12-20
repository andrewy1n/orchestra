from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from orchestra.tools import pinned_code
from orchestra.tools.errors import ToolError


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def _repo(tmp_path: Path, marker: str) -> Path:
    repo = tmp_path / "repo"
    (repo / "orchestra").mkdir(parents=True)
    (repo / "orchestra" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "orchestra" / "entry.py").write_text(
        f"import sys\nprint({marker!r}, *sys.argv[1:])\n", encoding="utf-8"
    )
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@example.com")
    _git(repo, "config", "user.name", "t")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "one")
    return repo


def _run(code: Path | None, cwd: Path) -> str:
    argv = pinned_code.module_argv(code, "orchestra.entry", ["x"])
    result = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, check=True)
    return result.stdout.strip()


def test_pinned_worker_keeps_importing_exported_commit_after_checkout_moves(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path, "one")
    code = pinned_code.export(repo, tmp_path / "run" / "code")

    (repo / "orchestra" / "entry.py").write_text("print('two')\n", encoding="utf-8")
    _git(repo, "commit", "-qam", "two")

    assert _run(code, repo) == "one x"
    assert _run(None, repo) == "two"


def test_export_raises_with_git_error_when_package_is_absent(tmp_path: Path) -> None:
    repo = tmp_path / "bare"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "f").write_text("f", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@example.com", "-c", "user.name=t", "commit", "-qm", "x")

    with pytest.raises(ToolError, match="git archive"):
        pinned_code.export(repo, tmp_path / "code")


def test_pin_variable_round_trips_and_is_removed_for_checks(tmp_path: Path) -> None:
    env = pinned_code.with_pin(tmp_path, {"A": "1"})

    assert pinned_code.pinned_path(env) == tmp_path
    assert pinned_code.without_pin(env) == {"A": "1"}
    assert pinned_code.pinned_path({"A": "1"}) is None


def test_module_argv_without_pin_uses_dash_m() -> None:
    assert pinned_code.module_argv(None, "m", ["a"]) == [sys.executable, "-m", "m", "a"]
