from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from orchestra.conductor.landing.worktree_setup import WorktreeSetupError, add_worktree


def _git(root: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=root, check=True, capture_output=True, text=True
    ).stdout


def _repo(root: Path, deliver: str) -> Path:
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "test@example.com")
    _git(root, "config", "user.name", "Test")
    config = (
        '[verify.unit]\nrunner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]\n'
        + deliver
    )
    (root / "orchestra.toml").write_text(config, encoding="utf-8")
    _git(root, "add", "orchestra.toml")
    _git(root, "commit", "-q", "-m", "init")
    _git(root, "branch", "work")
    return root


def test_setup_runs_once_in_the_new_worktree(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo", '[deliver]\nworktree_setup = "echo built > dist.txt"\n')
    tree = tmp_path / "tree"

    add_worktree(repo, tree, "work")

    assert (tree / "dist.txt").read_text(encoding="utf-8") == "built\n"


def test_no_setup_adds_a_plain_worktree(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo", "")
    tree = tmp_path / "tree"

    add_worktree(repo, tree, "work")

    assert (tree / "orchestra.toml").is_file()
    assert not (tree / "dist.txt").exists()


def test_failed_setup_removes_the_worktree_and_names_the_output(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo", '[deliver]\nworktree_setup = "echo no-node >&2; exit 4"\n')
    tree = tmp_path / "tree"

    with pytest.raises(WorktreeSetupError, match=r"exited 4(.|\n)*no-node"):
        add_worktree(repo, tree, "work")

    assert not tree.exists()
    assert str(tree) not in _git(repo, "worktree", "list")
