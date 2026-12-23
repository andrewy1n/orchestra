from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from canon_support import make_project

from orchestra.canon.backend import open_backend
from orchestra.canon.errors import JobWriteError
from orchestra.canon.registry import (
    RegistryError,
    add_project,
    find_project,
    registered_projects,
    registry_path,
    remove_project,
)
from orchestra.canon.sync import init_store
from orchestra.cli import main


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for name in ("CANON_STORE", "ORCHESTRA_STORE", "CANON_READONLY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    return tmp_path / "home"


def _repo(root: Path) -> Path:
    return make_project(root).project_root


def _global_repo(root: Path) -> Path:
    _repo(root)
    (root / ".canon" / "store-binding.json").write_text('{"store": "global"}')
    init_store(open_backend(root / ".canon"), ["score"])
    return root


def test_no_registry_file_means_no_projects() -> None:
    assert registered_projects() == []


def test_add_derives_an_id_that_survives_in_the_file(tmp_path: Path) -> None:
    added = add_project(_repo(tmp_path / "My_App"))
    assert (added.id, added.name, added.root) == ("my-app", "My_App", tmp_path / "My_App")
    assert registered_projects() == [added]


def test_add_twice_keeps_one_entry(tmp_path: Path) -> None:
    root = _repo(tmp_path / "app")
    assert add_project(root) == add_project(root)
    assert len(registered_projects()) == 1


def test_add_refuses_a_second_id_for_the_same_repo(tmp_path: Path) -> None:
    root = _repo(tmp_path / "app")
    add_project(root)
    with pytest.raises(RegistryError, match="already registered as app"):
        add_project(root, project_id="other")


def test_add_from_a_worktree_registers_the_primary_checkout(tmp_path: Path) -> None:
    root = _repo(tmp_path / "app")
    for args in (
        ["add", "-A"],
        ["commit", "-qm", "seed"],
        ["worktree", "add", "-q", str(tmp_path / "tree")],
    ):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)
    assert add_project(tmp_path / "tree").root == root


def test_add_refuses_a_taken_id_and_accepts_an_explicit_one(tmp_path: Path) -> None:
    add_project(_repo(tmp_path / "one" / "app"))
    second = _repo(tmp_path / "two" / "app")
    with pytest.raises(RegistryError, match="Set another with --id"):
        add_project(second)
    assert add_project(second, project_id="app-two").id == "app-two"


def test_add_refuses_two_repos_that_share_one_global_database(tmp_path: Path) -> None:
    add_project(_global_repo(tmp_path / "one" / "app"))
    with pytest.raises(RegistryError, match="same record database"):
        add_project(_global_repo(tmp_path / "two" / "app"), project_id="app-two")
    assert [entry.id for entry in registered_projects()] == ["app"]


def test_add_refuses_a_directory_without_a_store(tmp_path: Path) -> None:
    bare = tmp_path / "bare"
    bare.mkdir()
    with pytest.raises(RegistryError, match="Cannot open the store"):
        add_project(bare)
    assert registered_projects() == []


@pytest.mark.parametrize("project_id", ["Upper", "a/b", "..", "-a", "a--b", "a b"])
def test_add_refuses_an_id_that_is_not_a_url_segment(tmp_path: Path, project_id: str) -> None:
    with pytest.raises(RegistryError, match="Invalid project id"):
        add_project(_repo(tmp_path / "app"), project_id=project_id)


def test_add_is_refused_inside_an_agent_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _repo(tmp_path / "app")
    monkeypatch.setenv("ORCHESTRA_JOB", "1")
    with pytest.raises(JobWriteError):
        add_project(root)


def test_remove_leaves_the_store_alone(tmp_path: Path) -> None:
    root = _repo(tmp_path / "app")
    add_project(root)
    remove_project("app")
    assert registered_projects() == []
    assert (root / ".canon" / "canon.db").is_file()
    with pytest.raises(RegistryError, match="No project"):
        remove_project("app")


def test_open_ignores_the_store_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = _repo(tmp_path / "first"), _repo(tmp_path / "second")
    add_project(first)
    add_project(second)
    monkeypatch.setenv("CANON_STORE", str(first / ".canon"))
    monkeypatch.setenv("ORCHESTRA_STORE", str(first))
    entry = find_project("second")
    assert entry is not None
    assert entry.open().store_path == second / ".canon"


@pytest.mark.parametrize(
    "text",
    [
        "{",
        "[]",
        '{"projects": [{"id": "a"}]}',
        '{"projects": [{"id": "a", "name": "a", "root": "relative"}]}',
        '{"projects": [{"id": "a", "name": "a", "root": "/a"}, {"id": "a", "name": "b", "root": "/b"}]}',
    ],
)
def test_a_damaged_registry_is_an_error_and_is_not_overwritten(tmp_path: Path, text: str) -> None:
    root = _repo(tmp_path / "app")
    registry_path().parent.mkdir(parents=True, exist_ok=True)
    registry_path().write_text(text)
    with pytest.raises(RegistryError):
        add_project(root)
    assert registry_path().read_text() == text


def test_cli_lists_a_moved_repo_as_unavailable(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _repo(tmp_path / "app")
    assert main(["project", "add", str(root), "--name", "The App"]) == 0
    root.rename(tmp_path / "moved")
    capsys.readouterr()
    assert main(["project", "list", "--json"]) == 0
    (row,) = json.loads(capsys.readouterr().out)
    assert (row["id"], row["name"]) == ("app", "The App")
    assert "missing" in row["error"]
    assert main(["project", "remove", "app"]) == 0
    assert main(["project", "remove", "app"]) == 2
