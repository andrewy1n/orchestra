from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.tools import Git, ToolError


def _commit(git: Git, message: str) -> None:
    git.text("add", "-A")
    git.text("-c", "commit.gpgsign=false", "commit", "-m", message)


def test_real_repository_workflow(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git = Git(repo)
    git.text("init", "-b", "main")
    git.text("config", "user.name", "Test")
    git.text("config", "user.email", "test@example.com")
    blob = bytes(range(256))
    (repo / "shared.txt").write_text("base\n")
    (repo / "blob.bin").write_bytes(blob)
    _commit(git, "base")
    base = git.head()

    assert git.current_branch() == "main"
    assert git.status_porcelain() == ""
    assert git.show_bytes("HEAD", "blob.bin") == blob
    assert git.show_bytes("HEAD", "missing.bin") is None

    git.create_branch("side", "main")
    worktree = tmp_path / "side-worktree"
    git.add_worktree(worktree, "side")
    side = Git(worktree)
    assert side.current_branch() == "side"

    (worktree / "shared.txt").write_text("side change\n")
    _commit(side, "side change")
    (repo / "shared.txt").write_text("main change\n")
    _commit(git, "main change")

    assert git.is_ancestor(base, "main")
    assert git.is_ancestor(base, "side")
    assert not git.is_ancestor("main", "side")
    assert git.merge_base("main", "side") == base
    assert git.changed_paths(base, "side") == ("shared.txt",)

    result = git.merge("side")

    assert not result.clean
    assert result.unmerged == ("shared.txt",)
    assert "<<<<<<<" in (repo / "shared.txt").read_text()
    assert git.status_porcelain().startswith("UU shared.txt")

    git.text("merge", "--abort")
    assert git.head() == git.resolve("main")
    assert git.resolve("no-such-branch") is None

    try:
        git.is_ancestor("no-such-rev", "main")
    except ToolError as error:
        assert error.returncode is not None
    else:
        raise AssertionError("expected ToolError")


def test_primary_checkout_from_linked_worktree(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git = Git(repo)
    git.text("init", "-b", "main")
    git.text("config", "user.name", "Test")
    git.text("config", "user.email", "test@example.com")
    (repo / "a.txt").write_text("a\n")
    _commit(git, "base")
    linked = tmp_path / "linked"
    git.create_branch("side", "main")
    git.add_worktree(linked, "side")
    (repo / "sub").mkdir()

    assert Git(linked).root() == linked.resolve()
    assert Git(linked).primary_checkout() == repo.resolve()
    assert Git(repo / "sub").primary_checkout() == repo.resolve()


def test_a_symbolic_ref_is_absent_when_unset_and_raises_when_git_fails(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    git = Git(repo)
    git.text("init", "-b", "main")

    assert git.symbolic_target("refs/remotes/origin/HEAD") is None

    with pytest.raises(ToolError):
        Git(tmp_path).symbolic_target("refs/remotes/origin/HEAD")


def test_paths_with_special_characters_are_not_quoted(tmp_path: Path) -> None:
    git = Git(tmp_path)
    git.text("init", "-b", "main")
    git.text("config", "user.name", "Test")
    git.text("config", "user.email", "test@example.com")
    names = ("café.txt", 'tab\t"quote".txt')
    for name in names:
        (tmp_path / name).write_text("base\n")
    _commit(git, "base")
    git.text("switch", "-c", "side")
    for name in names:
        (tmp_path / name).write_text("side\n")
    _commit(git, "side")
    git.text("switch", "main")
    for name in names:
        (tmp_path / name).write_text("main\n")
    _commit(git, "main")

    assert set(git.tracked_paths("HEAD")) == set(names)
    assert set(git.merge("side").unmerged) == set(names)
    assert set(git.unmerged_paths()) == set(names)
