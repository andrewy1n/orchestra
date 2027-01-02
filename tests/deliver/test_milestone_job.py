from __future__ import annotations

import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest
from deliver_support import PHASE

from orchestra.canon.workspace import Workspace
from orchestra.cli import main
from orchestra.stage.deliver import job, milestone, milestone_job
from orchestra.tools import pinned_code
from orchestra.tools.cli_tool import process_alive
from tests.deliver.test_merge_loop_ci import MILESTONE_CONFIG
from tests.deliver.test_milestone_loop import SLUG, world
from tests.stage.test_plan_write import PASS, reply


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


@pytest.fixture
def real_worker(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    source = Path(__file__).resolve().parents[2]
    code = """import os
import runpy
import sys
sys.path.insert(0, sys.argv.pop(1))
from orchestra.stage.deliver import milestone
milestone._CANCEL_JOIN_SECONDS = float(os.environ.pop("MILESTONE_TEST_JOIN_SECONDS"))
class NoPull:
    def find_pull_request(self, head):
        return None
    def list_pull_requests(self):
        return ()
_real_run = milestone.run
def run(workspace, repo, slug, **kwargs):
    kwargs.setdefault("client_for", lambda root: NoPull())
    return _real_run(workspace, repo, slug, **kwargs)
milestone.run = run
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


def test_cancel_writes_cancelled_and_kills_a_running_build_job(
    tmp_path: Path, real_worker: pytest.MonkeyPatch
) -> None:
    land = MILESTONE_CONFIG.replace("[deliver]\n", '[deliver]\nsandbox = "off"\n', 1)
    _, repo, _ = world(tmp_path, land=land)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    claude = bin_dir / "claude"
    claude.write_text(
        f"#!{sys.executable}\n"
        "import json, os, signal, sys, time\n"
        "from pathlib import Path\n"
        f"PLAN = {reply()!r}\n"
        f"PASS = {PASS!r}\n"
        "prompt = sys.stdin.read()\n"
        "if prompt.startswith('# Plan phase'):\n"
        "    answer = PLAN\n"
        "elif prompt.startswith('# Review the plan'):\n"
        "    answer = PASS\n"
        "elif prompt.startswith('# Build task'):\n"
        "    signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "    signal.signal(signal.SIGINT, signal.SIG_IGN)\n"
        "    Path(os.environ['MILESTONE_TEST_JOB_PID']).write_text(str(os.getpid()))\n"
        "    while True:\n"
        "        time.sleep(1)\n"
        "else:\n"
        "    answer = 'done'\n"
        "print(json.dumps({'type': 'result', 'is_error': False, 'result': answer, 'usage': {}}))\n",
        encoding="utf-8",
    )
    claude.chmod(claude.stat().st_mode | stat.S_IXUSR)
    pid_file = tmp_path / "build-job.pid"
    real_worker.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")
    real_worker.setenv("MILESTONE_TEST_JOB_PID", str(pid_file))
    real_worker.setenv("MILESTONE_TEST_JOIN_SECONDS", "1")
    started = milestone_job.start(Workspace(repo), repo, repo, SLUG, parallel=2)
    run_dir = job.runs_dir(milestone.directory(repo, SLUG)) / started.run_id
    try:
        deadline = time.monotonic() + 20
        while not pid_file.is_file() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert pid_file.is_file(), (run_dir / "worker.log").read_text(errors="replace")
        job_pid = int(pid_file.read_text())
        assert process_alive(job_pid)
        cancel_started = time.monotonic()
        assert milestone_job.cancel(repo, SLUG)["state"] == "requested"
        ended = milestone_job.poll(repo, SLUG, wait_s=10)
        elapsed = time.monotonic() - cancel_started
    finally:
        if not (run_dir / "result.json").is_file():
            milestone_job.cancel(repo, SLUG)
    assert (ended["state"], ended["reason"], ended["exit_code"]) == (
        "done",
        "cancelled",
        2,
    )
    assert ended["detail"] == "The worker received a cancel signal."
    duration = ended["duration_s"]
    assert isinstance(duration, (int, float)) and not isinstance(duration, bool)
    assert duration >= 0.8
    assert elapsed >= 0.8
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and (process_alive(job_pid) or process_alive(started.pid)):
        time.sleep(0.05)
    assert not process_alive(job_pid)
    assert not process_alive(started.pid)


def test_request_defaults_parallel_and_rejects_outside_range(tmp_path: Path) -> None:
    payload = {
        "slug": "launch",
        "repo": str(tmp_path),
        "cwd": str(tmp_path),
        "store_root": str(tmp_path),
        "prefer": [],
        "exclude": [],
    }
    job.write_json(tmp_path / "request.json", payload)
    assert milestone_job.request(tmp_path).parallel == 1
    for value in (2, 3, 4):
        job.write_json(tmp_path / "request.json", {**payload, "parallel": value})
        assert milestone_job.request(tmp_path).parallel == value
    for value in (0, 5, True):
        job.write_json(tmp_path / "request.json", {**payload, "parallel": value})
        with pytest.raises(ValueError, match=r"--parallel.*1 to 4"):
            milestone_job.request(tmp_path)


def test_milestone_start_resolves_and_records_parallel(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], detached: pytest.MonkeyPatch
) -> None:
    path = Path.home() / ".canon" / "config.toml"
    if path.exists():
        path.unlink()
    _, repo, _ = world(tmp_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[queue]\nparallel = 3\n", encoding="utf-8")
    code = main(["deliver", "milestone", "--cwd", str(repo), SLUG])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    started = json.loads(captured.out)
    run_dir = job.runs_dir(milestone.directory(repo, SLUG)) / started["run_id"]
    request = json.loads((run_dir / "request.json").read_text(encoding="utf-8"))
    assert request["parallel"] == 3
    main(["deliver", "milestone", "--cancel", "--cwd", str(repo), SLUG])
    capsys.readouterr()
    code = main(["deliver", "milestone", "--cwd", str(repo), SLUG, "--parallel", "4"])
    captured = capsys.readouterr()
    assert code == 0, captured.err
    started = json.loads(captured.out)
    run_dir = job.runs_dir(milestone.directory(repo, SLUG)) / started["run_id"]
    request = json.loads((run_dir / "request.json").read_text(encoding="utf-8"))
    assert request["parallel"] == 4
    main(["deliver", "milestone", "--cancel", "--cwd", str(repo), SLUG])
    capsys.readouterr()
    code = main(["deliver", "milestone", "--cwd", str(repo), SLUG, "--parallel", "5"])
    captured = capsys.readouterr()
    assert code == 2
    assert "--parallel" in captured.err and "1 to 4" in captured.err
    code = main(["deliver", "milestone", "--poll", "--cwd", str(repo), SLUG, "--parallel", "2"])
    captured = capsys.readouterr()
    assert code == 2 and "--parallel" in captured.err
    code = main(["deliver", "milestone", "--cancel", "--cwd", str(repo), SLUG, "--parallel", "2"])
    captured = capsys.readouterr()
    assert code == 2 and "--parallel" in captured.err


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
