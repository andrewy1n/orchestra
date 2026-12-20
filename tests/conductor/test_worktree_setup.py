from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from orchestra.canon.types import Record
from orchestra.conductor.landing import worktree_setup
from orchestra.conductor.landing.landing import LandingPlace
from orchestra.conductor.landing.worktree_setup import WorktreeSetupError, add_worktree
from orchestra.conductor.tasks import wave
from orchestra.stage.deliver import preflight
from orchestra.tools.errors import ToolError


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


def test_timed_out_setup_removes_the_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worktree_setup, "SETUP_TIMEOUT_SECONDS", 1)
    repo = _repo(tmp_path / "repo", '[deliver]\nworktree_setup = "sleep 10"\n')
    tree = tmp_path / "tree"

    with pytest.raises(WorktreeSetupError, match="timed out after 1s"):
        add_worktree(repo, tree, "work")

    assert not tree.exists()


def test_a_branch_cut_before_the_setting_still_gets_setup(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo", "")
    config = repo / "orchestra.toml"
    config.write_text(
        config.read_text(encoding="utf-8") + '[deliver]\nworktree_setup = "touch set-up"\n',
        encoding="utf-8",
    )
    tree = tmp_path / "tree"

    add_worktree(repo, tree, "work")

    assert "worktree_setup" not in (tree / "orchestra.toml").read_text(encoding="utf-8")
    assert (tree / "set-up").is_file()


def test_an_unreadable_config_adds_no_worktree(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo", "")
    (repo / "orchestra.toml").write_text("[deliver\n", encoding="utf-8")
    tree = tmp_path / "tree"

    with pytest.raises(WorktreeSetupError, match="cannot read worktree setup"):
        add_worktree(repo, tree, "work")

    assert not tree.exists()


def test_a_failed_removal_keeps_the_setup_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path / "repo", '[deliver]\nworktree_setup = "echo no-node; exit 4"\n')

    def refuse(self: object, *args: str) -> str:
        raise ToolError("worktree is locked", ["git", *args], 128, "locked")

    monkeypatch.setattr(worktree_setup.Git, "text", refuse)

    with pytest.raises(WorktreeSetupError) as raised:
        add_worktree(repo, tmp_path / "tree", "work")

    assert "no-node" in str(raised.value)
    assert "also failed: worktree is locked" in str(raised.value)


_TASK = Record(
    id="rec-t1",
    record_type="score:work-item",
    subject="t1",
    payload={},
    lifecycle_state="in_progress",
    relationships={},
    revision="sha256:0",
    recorded_at="2026-12-20T00:00:00+00:00",
)


def _fail(error: Exception):
    def add(repo: Path, tree: Path, branch: str) -> None:
        raise error

    return add


@pytest.mark.parametrize(
    "error", [WorktreeSetupError("setup broke"), ToolError("git broke", ["git"], 1, "")]
)
def test_preflight_turns_a_worktree_error_into_a_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    repo = _repo(tmp_path / "repo", "")
    monkeypatch.setattr(preflight, "add_worktree", _fail(error))
    place = LandingPlace(repo=repo, worktree=tmp_path / "phase", branch="work", base="main")

    with pytest.raises(preflight.Refused, match="broke"):
        preflight._prepare_worktree(place)


def test_a_wave_turns_a_setup_error_into_a_wave_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path / "repo", "")
    monkeypatch.setattr(wave, "add_worktree", _fail(WorktreeSetupError("setup broke")))
    place = LandingPlace(repo=repo, worktree=tmp_path / "phase", branch="work", base="main")

    with pytest.raises(wave.WaveError, match="setup broke"):
        wave._prepare(place, "p", _TASK, closing=False)
