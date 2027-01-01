from __future__ import annotations

import os
import shlex
import sys
import time
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path

import pytest
from test_levels_cli import BASE
from test_plugin_checks import _install, _verdict

from orchestra.canon.types import JsonObject
from orchestra.conductor.verification.levels import budget, job, run_trigger
from orchestra.conductor.verification.levels.runner import run_single
from orchestra.tools import CliTool


@pytest.fixture
def pool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "host"
    monkeypatch.setenv(budget.LOCK_DIR, str(directory))
    monkeypatch.delenv(budget.OWNER, raising=False)
    return directory


def _catalog(root: Path, command: str, timeout: int = 10) -> None:
    root.mkdir()
    (root / "orchestra.toml").write_text(
        BASE
        + f"[checks.suite]\nkind = \"dynamic\"\ncommand = '{command}'\ntimeout = {timeout}\n"
        + '[checks.lint]\nkind = "static"\ncommand = "touch lint"\n'
        + '[levels.phase]\ntrigger = "phase-verify"\nbudget = 60\nchecks = ["suite"]\n',
        encoding="utf-8",
    )


def _wait(root: Path, run: str, ready: Callable[[JsonObject], bool]) -> JsonObject:
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        state = job.poll(root, run)
        if ready(state):
            return state
        assert state["state"] == job.RUNNING, state
        time.sleep(0.02)
    pytest.fail(f"timed out waiting for {run}: {job.poll(root, run)}")


def _done(state: JsonObject) -> bool:
    return state["state"] == job.DONE


def _queued(state: JsonObject) -> bool:
    return state.get("queued_check") == "suite"


def test_two_deliveries_queue_before_timeout_and_leave_static_checks_free(
    pool: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first, second = pool.parent / "first", pool.parent / "second"
    _catalog(first, "touch entered; while ! test -f release; do sleep 0.02; done")
    _catalog(second, "touch entered", timeout=1)
    owner = job.start(first, "phase-verify", "rev1", "main")
    try:
        _wait(first, owner, lambda state: (first / "entered").exists())
        monkeypatch.setenv("HOME", str(second))
        monkeypatch.setenv("TMPDIR", str(second))
        contender = job.start(second, "phase-verify", "rev2", "main")
        _wait(second, contender, _queued)
        assert run_single(second, "lint").status == "pass"
        assert (second / "lint").exists()
        time.sleep(1.05)
        assert _queued(job.poll(second, contender))
        assert not (second / "entered").exists()
    finally:
        (first / "release").touch()
    assert _wait(first, owner, _done)["reason"] == "completed"
    finished = _wait(second, contender, _done)
    results = finished["results"]
    assert isinstance(results, list) and len(results) == 1
    result = results[0]
    assert isinstance(result, dict) and result["status"] == "pass"
    assert isinstance(result["queue_s"], float) and result["queue_s"] >= 1
    assert isinstance(result["duration_s"], float) and result["duration_s"] < 1
    assert (second / "entered").exists()


def test_cancel_while_queued_never_launches_the_command(pool: Path) -> None:
    root = pool.parent / "repo"
    _catalog(root, "touch entered")
    with budget.verification_slot("busy"):
        contender = job.start(root, "phase-verify", "rev", "main")
        _wait(root, contender, _queued)
        assert job.cancel(root, contender) == "requested"
        assert _wait(root, contender, _done)["reason"] == "cancelled"
    assert not (root / "entered").exists()
    assert run_single(root, "suite").status == "pass"


def test_unusable_budget_fails_closed_without_running_the_check(pool: Path) -> None:
    root = pool.parent / "repo"
    _catalog(root, "touch entered")
    pool.touch()
    run = run_trigger(root, "phase-verify", "rev", base="main")
    assert run.blocked
    assert "verification admission failed" in run.outcomes[0].reason
    assert not (root / "entered").exists()


def test_timeout_stops_shell_children_before_releasing_the_budget(pool: Path) -> None:
    root = pool.parent / "repo"
    _catalog(root, "touch started; (sleep 1.4; touch leaked) & wait", timeout=1)
    assert run_single(root, "suite").status == "timeout"
    assert (root / "started").exists()
    time.sleep(0.6)
    assert not (root / "leaked").exists()


def test_plugin_and_command_share_a_slot_and_restore_the_environment(
    pool: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = pool.parent / "repo"
    _catalog(root, "true")
    config = root / "orchestra.toml"
    config.write_text(config.read_text().replace("command = 'true'", 'plugin = "stub"'))
    seen = _install(monkeypatch, _verdict("pass"))
    notifications: list[str | None] = []
    previous = os.environ.get(budget.WORKERS)
    with ExitStack() as owner:
        owner.enter_context(budget.verification_slot("command"))

        def notify(name: str | None) -> None:
            notifications.append(name)
            assert not seen
            owner.close()

        run = run_trigger(root, "phase-verify", "rev", base="main", on_queue=notify)
    assert notifications == ["suite", None]
    assert len(seen) == 1
    assert run.outcomes[0].status == "pass"
    assert os.environ.get(budget.WORKERS) == previous
    assert budget.OWNER not in os.environ


def _xdist_command() -> list[str]:
    return [
        sys.executable,
        "-m",
        "pytest",
        "-p",
        "tests.worker_budget",
        "-n",
        "auto",
        "--basetemp=.scratch",
    ]


@pytest.mark.parametrize("workers", ["0", "1"])
def test_direct_xdist_waits_for_a_delivery(
    pool: Path, monkeypatch: pytest.MonkeyPatch, workers: str
) -> None:
    root = pool.parent / "direct"
    root.mkdir()
    monkeypatch.setenv(budget.WORKERS, workers)
    (root / "test_child.py").write_text(
        'from pathlib import Path\ndef test_child():\n    Path("entered").touch()\n'
    )
    log = root / "pytest.log"
    with log.open("wb") as output, budget.verification_slot("delivery"):
        process = CliTool(root).start_process(_xdist_command(), stdout=output)
        deadline = time.monotonic() + 10
        while "queued for host verification" not in log.read_text():
            assert process.returncode is None and time.monotonic() < deadline, log.read_text()
            time.sleep(0.02)
        assert not (root / "entered").exists()
    assert process.wait(timeout=10) == 0, log.read_text()
    assert (root / "entered").exists()


def test_nested_xdist_inherits_the_slot_instead_of_waiting_on_itself(
    pool: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = pool.parent / "repo"
    monkeypatch.setenv(budget.WORKERS, "1")
    _catalog(root, shlex.join(_xdist_command()))
    (root / "test_child.py").write_text(
        'import os\ndef test_budget():\n    assert os.environ["PYTEST_XDIST_WORKER_COUNT"] == "1"\n'
    )
    outcome = run_single(root, "suite")
    assert outcome.status == "pass", outcome.output_tail


def test_worker_budget_respects_smaller_requests_and_does_not_leak(
    pool: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = pool.parent / "repo"
    _catalog(root, 'echo "$PYTEST_XDIST_AUTO_NUM_WORKERS" > workers')
    for request in (1, 1000):
        monkeypatch.setenv(budget.WORKERS, str(request))
        assert run_single(root, "suite").status == "pass"
        assert int((root / "workers").read_text()) == min(request, budget.worker_limit())
        assert os.environ[budget.WORKERS] == str(request)
        assert budget.OWNER not in os.environ


def _passing_files(root: Path, count: int) -> list[str]:
    names = [f"test_{number}.py" for number in range(count)]
    for name in names:
        (root / name).write_text("def test_pass():\n    pass\n")
    return names


@pytest.mark.parametrize("target", ["{}", "{}::test_pass"], ids=["file", "node"])
def test_a_small_direct_run_does_not_wait_for_the_host_lane(
    pool: Path, monkeypatch: pytest.MonkeyPatch, target: str
) -> None:
    root = pool.parent / "direct"
    root.mkdir()
    monkeypatch.delenv(budget.WORKERS, raising=False)
    (root / "test_child.py").write_text(
        "import os\nfrom pathlib import Path\n"
        'def test_pass():\n    Path("workers").write_text(os.environ["PYTEST_XDIST_WORKER_COUNT"])\n'
    )
    log = root / "pytest.log"
    with log.open("wb") as output, budget.verification_slot("delivery"):
        process = CliTool(root).start_process(
            [*_xdist_command(), target.format("test_child.py")], stdout=output
        )
        assert process.wait(timeout=20) == 0, log.read_text()
    assert int((root / "workers").read_text()) == min(2, budget.worker_limit())


def test_small_runs_use_their_lane_one_at_a_time(pool: Path) -> None:
    root = pool.parent / "direct"
    root.mkdir()
    files = _passing_files(root, 10)
    log = root / "pytest.log"
    pool.mkdir()
    with log.open("wb") as output, budget.verification_slot("other", small=True):
        process = CliTool(root).start_process([*_xdist_command(), *files], stdout=output)
        deadline = time.monotonic() + 15
        while "queued for host verification" not in log.read_text():
            assert process.returncode is None and time.monotonic() < deadline, log.read_text()
            time.sleep(0.02)
    assert process.wait(timeout=20) == 0, log.read_text()


@pytest.mark.parametrize("shape", ["no path", "directory", "not a file", "eleven files"])
def test_a_larger_direct_run_waits_for_the_host_lane(pool: Path, shape: str) -> None:
    root = pool.parent / "direct"
    (root / "suite").mkdir(parents=True)
    _passing_files(root / "suite", 1)
    files = _passing_files(root, 11)
    targets = {
        "no path": [],
        "directory": [files[0], "suite"],
        "not a file": [files[0], "missing.py"],
        "eleven files": files,
    }[shape]
    log = root / "pytest.log"
    with log.open("wb") as output, budget.verification_slot("delivery"):
        process = CliTool(root).start_process([*_xdist_command(), *targets], stdout=output)
        deadline = time.monotonic() + 15
        while "queued for host verification" not in log.read_text():
            assert process.returncode is None and time.monotonic() < deadline, log.read_text()
            time.sleep(0.02)
    process.wait(timeout=20)


def _job_repo(pool: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = pool.parent / "job"
    (root / "guards").mkdir(parents=True)
    (root / "other").mkdir()
    (root / "pytest.ini").write_text("[pytest]\n")
    (root / "guards" / "test_guard.py").write_text("def test_pass():\n    pass\n")
    (root / "other" / "test_other.py").write_text("def test_pass():\n    pass\n")
    builder = budget.job_pytest_paths(root, [("uv run pytest -q -p no:x -n auto guards", None)])
    monkeypatch.setenv(budget.JOB_PYTEST_PATHS, builder)
    return root


def _job_run(root: Path, targets: list[str], auto: bool) -> tuple[int, str]:
    workers = ["-n", "auto"] if auto else []
    command = [sys.executable, "-m", "pytest", "-p", "tests.worker_budget", *workers]
    log = root / "pytest.log"
    with log.open("wb") as output:
        process = CliTool(root).start_process(
            [*command, "--basetemp=.scratch", *targets], stdout=output, stderr=output
        )
        code = process.wait(timeout=30)
    return code, log.read_text()


@pytest.mark.parametrize("auto", [False, True], ids=["serial", "auto"])
@pytest.mark.parametrize(
    "shape", ["one file", "one node", "builder check", "builder check with slash"]
)
def test_a_job_run_that_is_narrow_or_a_builder_check_starts(
    pool: Path, monkeypatch: pytest.MonkeyPatch, shape: str, auto: bool
) -> None:
    root = _job_repo(pool, monkeypatch)
    targets = {
        "one file": ["other/test_other.py"],
        "one node": ["other/test_other.py::test_pass"],
        "builder check": ["guards"],
        "builder check with slash": ["guards/"],
    }[shape]

    code, log = _job_run(root, targets, auto)

    assert code == 0, log


@pytest.mark.parametrize("auto", [False, True], ids=["serial", "auto"])
@pytest.mark.parametrize("shape", ["no path", "folder", "eleven files", "builder and more"])
def test_a_wide_job_run_stops_before_it_collects_or_waits(
    pool: Path, monkeypatch: pytest.MonkeyPatch, shape: str, auto: bool
) -> None:
    root = _job_repo(pool, monkeypatch)
    files = _passing_files(root, 11)
    targets = {
        "no path": [],
        "folder": ["other"],
        "eleven files": files,
        "builder and more": ["guards", "other"],
    }[shape]

    with budget.verification_slot("delivery"):
        code, log = _job_run(root, targets, auto)

    assert code == pytest.ExitCode.USAGE_ERROR, log
    assert "1 to 10 named test files" in log
    assert "builder check (guards)" in log
    assert "queued for host verification" not in log
    assert "collected" not in log


def test_the_runs_that_an_accepted_job_run_starts_are_not_limited(
    pool: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = _job_repo(pool, monkeypatch)
    (root / "other" / "test_other.py").write_text(
        "import subprocess, sys\n"
        "def test_child():\n"
        '    command = [sys.executable, "-m", "pytest", "-p", "tests.worker_budget", "guards"]\n'
        "    assert subprocess.run(command).returncode == 0\n"
    )

    code, log = _job_run(root, ["other/test_other.py"], True)

    assert code == 0, log


@pytest.mark.parametrize("owned", [True, False], ids=["below a check", "direct"])
def test_the_small_worker_limit_applies_only_to_a_run_that_takes_the_small_lane(
    pool: Path, monkeypatch: pytest.MonkeyPatch, owned: bool
) -> None:
    root = pool.parent / "direct"
    root.mkdir()
    (root / "test_child.py").write_text(
        "import os\nfrom pathlib import Path\n"
        'def test_pass():\n    Path("workers").write_text(os.environ["PYTEST_XDIST_WORKER_COUNT"])\n'
    )
    monkeypatch.setenv(budget.WORKERS, "3")
    if owned:
        monkeypatch.setenv(budget.OWNER, str(os.getpid()))
    log = root / "pytest.log"
    with log.open("wb") as output:
        process = CliTool(root).start_process([*_xdist_command(), "test_child.py"], stdout=output)
        assert process.wait(timeout=30) == 0, log.read_text()

    workers = int((root / "workers").read_text())
    assert workers == (min(3, _host_limit()) if owned else min(2, _host_limit()))


def _host_limit() -> int:
    cpus = len(os.sched_getaffinity(0))
    return max(1, cpus // 2)
