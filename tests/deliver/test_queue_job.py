from __future__ import annotations

import sys
from pathlib import Path

import pytest

from orchestra.canon.workspace import Workspace
from orchestra.stage.deliver import job, queue_job, queue_store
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
from orchestra.stage.deliver import queue_run
def wait(self, root, kind, slug, may_start, gate=None, cancelled=None):
    if os.environ.get("QUEUE_TEST_CRASH"):
        with (Path(sys.argv[1]) / "test-attempts").open("a") as attempts:
            print(os.getpid(), file=attempts)
        os._exit(1)
    if cancelled is not None:
        self.sleep(60)
    while True:
        time.sleep(1)
def before_item(self):
    with (Path(sys.argv[1]) / "test-attempts").open("a") as attempts:
        print(os.getpid(), file=attempts)
    os._exit(1)
queue_run.Runner.item = wait
if os.environ.get("QUEUE_TEST_START_CRASH"):
    queue_run.Runner.checked_records = before_item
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


@pytest.mark.parametrize("parallel", [0, 5])
def test_start_rejects_parallel_outside_range(tmp_path: Path, parallel: int) -> None:
    with pytest.raises(ValueError, match=r"--parallel.*1 to 4"):
        queue_job.start(Workspace(tmp_path), tmp_path, tmp_path, "06:00", parallel=parallel)


def test_request_reads_parallel_and_defaults_for_old_runs(tmp_path: Path) -> None:
    path = tmp_path / "request.json"
    payload = {
        "repo": str(tmp_path),
        "cwd": str(tmp_path),
        "store_root": str(tmp_path),
        "slug": "queue",
        "until": 100,
        "prefer": [],
        "exclude": [],
    }
    job.write_json(path, payload)
    assert queue_job.request(tmp_path).parallel == 1
    job.write_json(path, {**payload, "parallel": 2})
    assert queue_job.request(tmp_path).parallel == 2
    job.write_json(path, {**payload, "parallel": True})
    with pytest.raises(ValueError, match="--parallel"):
        queue_job.request(tmp_path)


@pytest.mark.parametrize("parallel", [1, 2, 3, 4])
def test_worker_holds_driver_and_cancel_requeues_item(
    tmp_path: Path, detached: pytest.MonkeyPatch, parallel: int
) -> None:
    _, repo, _ = world(tmp_path)
    workspace = Workspace(repo)
    queue_store.add(workspace, repo, SLUG)
    until = "2099-01-01T00:00:00+00:00"
    started = queue_job.start(workspace, repo, repo, until, parallel=parallel)
    run_dir = job.runs_dir(queue_store.directory(repo)) / started.run_id
    assert queue_job.request(run_dir).parallel == parallel
    try:
        assert queue_job.poll(repo) == {
            "state": "running",
            "run_id": started.run_id,
            "exit_code": 3,
        }
        with pytest.raises(job.ActiveDeliver, match="already active"):
            queue_job.start(workspace, repo, repo, until)
    finally:
        assert queue_job.cancel(repo)["state"] == "requested"
    result = queue_job.poll(repo, wait_s=5)
    assert (result["reason"], result["exit_code"]) == ("cancelled", 2)
    report = result["report"]
    assert isinstance(report, str) and Path(report).is_file()
    data = job.read_json_object(run_dir / "report.json")
    assert data is not None and data["parallel"] == parallel
    assert queue_store.items(queue_store.directory(repo))[0]["status"] == "pending"


def test_worker_restarts_until_one_item_hits_crash_limit(
    tmp_path: Path, detached: pytest.MonkeyPatch
) -> None:
    _, repo, _ = world(tmp_path)
    queue_store.add(Workspace(repo), repo, SLUG)
    detached.setenv("QUEUE_TEST_CRASH", "1")
    started = queue_job.start(Workspace(repo), repo, repo, "2099-01-01T00:00:00+00:00")
    result = queue_job.poll(repo, wait_s=5)
    assert (result["run_id"], result["reason"], result["exit_code"]) == (
        started.run_id,
        "complete",
        0,
    )
    item = queue_store.items(queue_store.directory(repo))[0]
    assert (item["status"], item["crashes"]) == ("stopped", 2)


def test_three_consecutive_worker_deaths_stop_the_run(
    tmp_path: Path, detached: pytest.MonkeyPatch
) -> None:
    _, repo, _ = world(tmp_path)
    queue_store.add(Workspace(repo), repo, SLUG)
    detached.setenv("QUEUE_TEST_START_CRASH", "1")
    started = queue_job.start(Workspace(repo), repo, repo, "2099-01-01T00:00:00+00:00")
    result = queue_job.poll(repo, wait_s=5)
    assert (result["run_id"], result["reason"], result["exit_code"]) == (
        started.run_id,
        "crash-limit",
        2,
    )
    root = queue_store.directory(repo)
    attempts = job.runs_dir(root) / started.run_id / "test-attempts"
    assert len(attempts.read_text().splitlines()) == 3
    assert queue_store.items(root)[0]["status"] == "pending"
