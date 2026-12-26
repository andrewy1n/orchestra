from __future__ import annotations

import sys
from pathlib import Path

import pytest
from deliver_support import PHASE

from orchestra.canon.workspace import Workspace
from orchestra.stage.deliver import job, milestone, milestone_job
from orchestra.tools import pinned_code
from tests.deliver.test_milestone_loop import SLUG, world


@pytest.fixture
def detached(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    source = Path(__file__).resolve().parents[2]
    code = """import os
import runpy
import sys
import time
from pathlib import Path
sys.path.insert(0, sys.argv.pop(1))
from orchestra.stage.deliver import milestone
def wait(*args, **kwargs):
    if os.environ.get("MILESTONE_TEST_CRASH"):
        with (Path(sys.argv[1]) / "test-attempts").open("a") as attempts:
            print(os.getpid(), file=attempts)
        os._exit(1)
    while True:
        time.sleep(1)
milestone.run = wait
module = sys.argv.pop(1)
runpy.run_module(module, run_name="__main__")
"""
    monkeypatch.setattr(pinned_code, "export", lambda repo, destination: destination)
    monkeypatch.setattr(
        pinned_code,
        "module_argv",
        lambda path, module, args: [sys.executable, "-c", code, str(source), module, *args],
    )

    return monkeypatch


def test_start_poll_cancel_and_refuse_active(tmp_path: Path, detached: pytest.MonkeyPatch) -> None:
    _, repo, _ = world(tmp_path)
    workspace = Workspace(repo)
    started = milestone_job.start(workspace, repo, repo, SLUG)
    try:
        state = milestone_job.poll(repo, SLUG)
        assert (state["state"], state["run_id"], state["exit_code"]) == (
            "running",
            started.run_id,
            3,
        )
        with pytest.raises(job.ActiveDeliver, match="already active"):
            milestone_job.start(workspace, repo, repo, SLUG)
    finally:
        assert milestone_job.cancel(repo, SLUG)["state"] == "requested"
    ended = milestone_job.poll(repo, SLUG, wait_s=5)
    assert (ended["state"], ended["reason"], ended["exit_code"]) == ("done", "cancelled", 2)
    assert len(list(job.runs_dir(milestone.directory(repo, SLUG)).iterdir())) == 1


@pytest.mark.parametrize("slug", [SLUG, "missing"])
def test_refused_start_leaves_no_run_or_record(tmp_path: Path, slug: str) -> None:
    project, repo, _ = world(tmp_path)
    phase = project.resolve("score:phase", PHASE)
    project.update(phase["id"], transition="withdrawn")
    before = project.records()
    with pytest.raises(milestone.Refused, match=r"no phases|does not exist"):
        milestone_job.start(Workspace(repo), repo, repo, slug)
    assert not milestone.directory(repo, slug).exists()
    assert project.records() == before


def test_poll_restarts_a_crashed_worker_twice(
    tmp_path: Path,
    detached: pytest.MonkeyPatch,
) -> None:
    _, repo, _ = world(tmp_path)
    detached.setenv("MILESTONE_TEST_CRASH", "1")
    started = milestone_job.start(Workspace(repo), repo, repo, SLUG)
    result = milestone_job.poll(repo, SLUG, wait_s=5)
    assert result["run_id"] == started.run_id
    assert result["result"] == "stopped"
    assert result["reason"] == "crash-limit"
    directory = milestone.directory(repo, SLUG)
    attempts = job.runs_dir(directory) / started.run_id / "test-attempts"
    assert len(attempts.read_text().splitlines()) == 3
    assert milestone.state(directory) == {"restarts": 0}
