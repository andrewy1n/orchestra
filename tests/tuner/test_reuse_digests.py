from __future__ import annotations

import dataclasses
import re
import subprocess
from pathlib import Path

import pytest

from orchestra.config.project_config import CheckSpec
from orchestra.tools.errors import ToolError
from orchestra.tuner.catalog import paths_in_scope
from orchestra.tuner.evidence.digests import (
    execution_digest,
    index_scope_digest,
    scope_digest,
)

HEX = re.compile(r"^[0-9a-f]+$")


def git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-q")
    (tmp_path / "src").mkdir()
    (tmp_path / "docs").mkdir()
    (tmp_path / "src" / "a.py").write_text("a = 1\n")
    (tmp_path / "docs" / "d.md").write_text("doc\n")
    git(tmp_path, "add", "-A")
    git(tmp_path, "commit", "-q", "-m", "init")
    return tmp_path


def commit_all(root: Path) -> None:
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "change")


def test_scope_digest_is_non_empty_hex(repo: Path):
    assert HEX.match(scope_digest(repo, ("src",), "HEAD"))


def test_scope_digest_unchanged_by_change_outside_scope(repo: Path):
    before = scope_digest(repo, ("src",), "HEAD")
    (repo / "docs" / "d.md").write_text("changed\n")
    commit_all(repo)
    assert scope_digest(repo, ("src",), "HEAD") == before
    assert before != ""


def test_scope_digest_changes_on_change_inside_scope(repo: Path):
    before = scope_digest(repo, ("src",), "HEAD")
    (repo / "src" / "a.py").write_text("a = 2\n")
    commit_all(repo)
    after = scope_digest(repo, ("src",), "HEAD")
    assert after != before
    assert HEX.match(after)


def test_scope_digest_empty_scope_covers_whole_tree(repo: Path):
    before = scope_digest(repo, (), "HEAD")
    assert HEX.match(before)
    (repo / "docs" / "d.md").write_text("changed\n")
    commit_all(repo)
    assert scope_digest(repo, (), "HEAD") != before


def test_scope_digest_raises_on_git_failure(tmp_path: Path):
    with pytest.raises(ToolError):
        scope_digest(tmp_path, ("src",), "HEAD")


def test_scope_digest_raises_on_unknown_revision(repo: Path):
    with pytest.raises(ToolError):
        scope_digest(repo, ("src",), "no-such-rev")


def test_index_digest_equals_revision_digest_after_commit(repo: Path):
    (repo / "src" / "a.py").write_text("a = 3\n")
    git(repo, "add", "-A")
    staged = index_scope_digest(repo, ("src",))
    commit_all(repo)
    assert staged != ""
    assert staged == scope_digest(repo, ("src",), "HEAD")


def test_index_digest_empty_scope_equals_revision_digest_after_commit(repo: Path):
    (repo / "docs" / "d.md").write_text("changed\n")
    git(repo, "add", "-A")
    staged = index_scope_digest(repo, ())
    commit_all(repo)
    assert staged != ""
    assert staged == scope_digest(repo, (), "HEAD")


def test_index_digest_raises_on_git_failure(tmp_path: Path):
    with pytest.raises(ToolError):
        index_scope_digest(tmp_path, ("src",))


CHECK = CheckSpec(id="c", kind="command", command="pytest", cwd="pkg", plugin="p", timeout=60)


def test_execution_digest_same_check_same_digest():
    assert execution_digest(CHECK) == execution_digest(dataclasses.replace(CHECK))


def test_execution_digest_is_non_empty_hex():
    assert HEX.match(execution_digest(CHECK))


@pytest.mark.parametrize(
    "change",
    [
        {"command": "ruff"},
        {"cwd": "other"},
        {"plugin": "q"},
        {"timeout": 61},
    ],
)
def test_execution_digest_changes_with_identity_field(change: dict):
    assert execution_digest(dataclasses.replace(CHECK, **change)) != execution_digest(CHECK)


def add_plain_directory_files(repo: Path) -> None:
    (repo / "src" / "sub").mkdir()
    (repo / "srcx").mkdir()
    (repo / "other").mkdir()
    (repo / "src" / "sub" / "b.py").write_text("b = 1\n")
    (repo / "srcx" / "c.py").write_text("c = 1\n")
    (repo / "other" / "d.py").write_text("d = 1\n")
    commit_all(repo)


def test_scope_digest_plain_directory_changes_with_file_inside(repo: Path):
    add_plain_directory_files(repo)
    before = scope_digest(repo, ("src",), "HEAD")
    (repo / "src" / "a.py").write_text("a = 2\n")
    commit_all(repo)
    assert scope_digest(repo, ("src",), "HEAD") != before


def test_scope_digest_plain_directory_unchanged_by_file_outside(repo: Path):
    add_plain_directory_files(repo)
    before = scope_digest(repo, ("src",), "HEAD")
    (repo / "other" / "d.py").write_text("d = 2\n")
    commit_all(repo)
    assert scope_digest(repo, ("src",), "HEAD") == before


@pytest.mark.parametrize("item", ["src", "src/"])
def test_scope_digest_plain_directory_agrees_with_paths_in_scope(repo: Path, item: str):
    add_plain_directory_files(repo)
    tracked = subprocess.run(
        ["git", "ls-files"], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.splitlines()
    selected = set(paths_in_scope([item], tracked))
    covered: set[str] = set()
    for path in tracked:
        before = scope_digest(repo, (item,), "HEAD")
        file = repo / path
        original = file.read_text()
        file.write_text(original + "# touched\n")
        commit_all(repo)
        if scope_digest(repo, (item,), "HEAD") != before:
            covered.add(path)
    assert covered == selected
