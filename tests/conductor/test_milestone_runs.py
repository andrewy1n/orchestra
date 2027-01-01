from __future__ import annotations

import fcntl
import os
from pathlib import Path

import pytest

from orchestra.conductor.agents.milestone_runs import (
    CANCELLED_DETAIL,
    DRIVER_LOCK,
    LATEST_FILE,
    RUNS_DIR,
    milestone_dir,
    milestone_runs,
    milestone_runs_fingerprint,
)
from orchestra.conductor.agents.telemetry import TelemetryError
from orchestra.tools.git import Git


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git = Git(root)
    git.run("init", "-q")
    git.run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init", "--allow-empty")
    return root


def _run(repo: Path, slug: str, result: dict[str, object] | None) -> Path:
    directory = milestone_dir(repo, slug)
    run_dir = directory / RUNS_DIR / "r1"
    run_dir.mkdir(parents=True)
    (directory / LATEST_FILE).write_text('{"run_id": "r1"}', encoding="utf-8")
    if result is not None:
        import json

        (run_dir / "result.json").write_text(json.dumps(result), encoding="utf-8")
    return run_dir


def _hold_lock(path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return fd


def test_no_milestone_directory_or_repository_gives_no_runs(tmp_path: Path, repo: Path) -> None:
    assert milestone_runs(tmp_path) == {}
    assert milestone_runs(repo) == {}


def test_a_held_driver_lock_is_running(repo: Path) -> None:
    fd = _hold_lock(milestone_dir(repo, "launch") / DRIVER_LOCK)
    try:
        runs = milestone_runs(repo)
    finally:
        os.close(fd)

    assert runs["launch"].state == "running"
    assert runs["launch"].running
    assert milestone_runs(repo) == {}


@pytest.mark.parametrize(
    ("result", "detail"),
    [
        ({"result": "stopped", "detail": "The store locked."}, "The store locked."),
        ({"reason": "cancelled", "exit_code": 2}, CANCELLED_DETAIL),
        (None, "The worker ended and wrote no result."),
    ],
)
def test_a_free_lock_and_unfinished_latest_run_are_stopped(
    repo: Path, result: dict[str, object] | None, detail: str
) -> None:
    _run(repo, "launch", result)

    [run] = milestone_runs(repo).values()

    assert (run.slug, run.state, run.detail) == ("launch", "stopped", detail)


def test_a_finished_run_is_not_stopped(repo: Path) -> None:
    _run(repo, "launch", {"result": "ready", "url": "https://example.test/pr/1"})

    assert milestone_runs(repo) == {}


def test_a_corrupt_run_file_fails(tmp_path: Path, repo: Path) -> None:
    run_dir = _run(repo, "launch", {"result": "stopped"})
    (run_dir / "result.json").write_text("{", encoding="utf-8")

    with pytest.raises(TelemetryError, match=r"result\.json"):
        milestone_runs(repo)


def test_the_fingerprint_moves_when_a_run_starts_and_ends(repo: Path) -> None:
    before = milestone_runs_fingerprint(repo)
    config = milestone_dir(repo, "launch") / DRIVER_LOCK
    fd = _hold_lock(config)
    started = milestone_runs_fingerprint(repo)
    os.close(fd)
    ended = milestone_runs_fingerprint(repo)

    assert started != before
    assert ended != started
    assert "held" in started
    assert "free" in ended
