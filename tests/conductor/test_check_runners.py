from __future__ import annotations

import json
import os
import shlex
import signal
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest
from canon_support import make_project
from check_runner_support import (
    ContractRunner,
    context_for,
    make_work,
    run_contract,
    run_sync,
)

from orchestra.canon.extensions import resolve_plugin
from orchestra.canon.workspace import data_dir
from orchestra.conductor.verification.levels import budget, run_trigger
from orchestra.conductor.verification.runners.github_actions import GitHubActionsRunner
from orchestra.conductor.verification.runners.local import LocalRunner
from orchestra.config.project_config import ProjectConfigError
from orchestra.tools import Git
from orchestra.tools.cli_tool import ProcessLock
from orchestra.tuner.plugins.work import TestGroup, TestWork
from orchestra.tuner.selection.coverage_map import MAP_FILENAME
from orchestra.tuner.selection.durations import TIMES_FILENAME, read_test_times

REPO_ROOT = Path(__file__).resolve().parents[2]
_PYTEST = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]


def _config(
    *,
    always: list[str] | None = None,
    check_extra: str = "",
    extra: str = "",
    test_source: str = "def test_app():\n    assert True\n",
) -> str:
    runner = [*_PYTEST, "{tests}", "--junitxml={report}"]
    lines = [
        "[verify.unit]",
        f"runner = {json.dumps(runner)}",
        "",
        "[verify.test-impacted]",
        'base = "main"',
        'source_roots = ["src"]',
        'full_suite = ["full"]',
        "max_map_age_days = 14",
        'batches = [["tests"]]',
        f"always = {json.dumps(always or [])}",
        "",
        "[checks.full]",
        'kind = "dynamic"',
        'command = "true"',
        "",
        "[checks.test-impacted]",
        'kind = "dynamic"',
        'plugin = "test-impacted"',
        check_extra,
        "",
        "[levels.task]",
        'trigger = "task-close"',
        "budget = 60",
        'checks = ["test-impacted"]',
        "",
        extra,
    ]
    return "\n".join(lines) + "\n"


def _impacted_repo(
    tmp_path: Path,
    *,
    config: str | None = None,
    changed: str = "src",
    test_source: str = "def test_app():\n    assert True\n",
) -> tuple[Path, str, Path]:
    project = make_project(tmp_path)
    root = tmp_path
    git = Git(root)
    (root / "src").mkdir(exist_ok=True)
    (root / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (root / "tests").mkdir(exist_ok=True)
    (root / "tests" / "test_app.py").write_text(test_source, encoding="utf-8")
    (root / "README.md").write_text("readme\n", encoding="utf-8")
    body = config if config is not None else _config(test_source=test_source)
    (root / "orchestra.toml").write_text(body, encoding="utf-8")
    git.text("add", "-A")
    git.text("commit", "-qm", "base")
    git.text("branch", "-M", "main")
    main = git.text("rev-parse", "HEAD")
    map_path = data_dir(project) / MAP_FILENAME
    map_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "commit": main,
                "entries": {"src/app.py": ["tests/test_app.py"]},
            }
        ),
        encoding="utf-8",
    )
    git.text("switch", "-qc", "work")
    if changed == "src":
        (root / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    else:
        (root / "README.md").write_text("changed\n", encoding="utf-8")
    git.text("add", "-A")
    git.text("commit", "-qm", "change")
    return root, git.text("rev-parse", "HEAD"), map_path


def _wait_until(predicate, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.01)
    pytest.fail("timed out waiting for condition")


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _slot_free(lane: Path) -> bool:
    with ProcessLock.open(lane) as lock:
        return lock.acquire(blocking=False)


def _hold_slot(tmp_path: Path, lane: Path) -> tuple[subprocess.Popen[str], Path]:
    ready = tmp_path / "holder-ready"
    release = tmp_path / "holder-release"
    script = """
import sys, time
from pathlib import Path
from orchestra.conductor.verification.levels import budget
ready, release = Path(sys.argv[1]), Path(sys.argv[2])
with budget.verification_slot("holder"):
    ready.write_text("1")
    while not release.exists():
        time.sleep(0.01)
"""
    env = dict(os.environ)
    env[budget.LOCK_DIR] = str(lane)
    env.pop(budget.OWNER, None)
    process = subprocess.Popen(
        [sys.executable, "-c", script, str(ready), str(release)],
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_until(ready.is_file)
    except BaseException:
        process.kill()
        process.wait()
        raise
    return process, release


def _release(process: subprocess.Popen[str], release: Path) -> None:
    release.touch()
    process.wait(timeout=10)
    out, err = process.communicate(timeout=1)
    assert process.returncode == 0, f"{out}\n{err}"


@pytest.fixture
def lane(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "lane"
    monkeypatch.setenv(budget.LOCK_DIR, str(directory))
    monkeypatch.delenv(budget.OWNER, raising=False)
    return directory


def test_local_runner_is_registered_in_the_check_runner_scope() -> None:
    factory = resolve_plugin("conductor.check_runner", "local").load()
    assert callable(factory)
    assert isinstance(factory(), LocalRunner)


def test_local_runner_passes_the_contract(tmp_path: Path) -> None:
    run_contract(LocalRunner(), tmp_path / "contract-local")


def test_github_actions_runner_is_registered_in_the_check_runner_scope() -> None:
    factory = resolve_plugin("conductor.check_runner", "github-actions").load()
    assert callable(factory)
    assert isinstance(factory(), GitHubActionsRunner)


def test_a_test_only_runner_passes_the_same_contract(tmp_path: Path) -> None:
    run_contract(ContractRunner(), tmp_path / "contract-test")


def test_empty_selection_finishes_while_another_process_holds_the_slot(
    tmp_path: Path, lane: Path
) -> None:
    root, head, _map_path = _impacted_repo(tmp_path, changed="readme")
    holder, release = _hold_slot(tmp_path, lane)
    with ThreadPoolExecutor(max_workers=1) as threads:
        try:
            future = threads.submit(run_trigger, root, "task-close", head, base="main")
            run = future.result(timeout=10)
            (outcome,) = run.outcomes
            assert outcome.status == "pass"
            assert json.loads(outcome.output_tail)["files"] == []
            assert holder.poll() is None
        finally:
            _release(holder, release)


def test_selection_error_fails_before_the_slot_without_running_a_test(
    tmp_path: Path, lane: Path
) -> None:
    root, head, map_path = _impacted_repo(tmp_path)
    map_path.unlink()
    holder, release = _hold_slot(tmp_path, lane)
    with ThreadPoolExecutor(max_workers=1) as threads:
        try:
            future = threads.submit(run_trigger, root, "task-close", head, base="main")
            run = future.result(timeout=10)
            (outcome,) = run.outcomes
            assert outcome.status == "fail"
            assert "CoverageMapError" in outcome.reason
            assert str(map_path) in outcome.reason
            assert not (root / "ran").exists()
            assert holder.poll() is None
        finally:
            _release(holder, release)


def test_failed_selection_runs_refresh_and_selects_again_before_the_slot(
    tmp_path: Path, lane: Path
) -> None:
    root = tmp_path / "refresh"
    root.mkdir(parents=True)
    project = make_project(root)
    git = Git(root)
    (root / "src").mkdir(exist_ok=True)
    (root / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (root / "tests").mkdir(exist_ok=True)
    (root / "tests" / "test_app.py").write_text(
        'from pathlib import Path\n\ndef test_app():\n    Path("ran").touch()\n',
        encoding="utf-8",
    )
    map_path = data_dir(project) / MAP_FILENAME
    good = json.dumps(
        {
            "schema_version": 1,
            "commit": "",
            "entries": {"src/app.py": ["tests/test_app.py"]},
        }
    )
    (root / "good-map.json").write_text(good, encoding="utf-8")
    refresh = f"cp good-map.json {shlex.quote(str(map_path))}"
    (root / "orchestra.toml").write_text(
        _config(check_extra=f"refresh = {json.dumps(refresh)}"), encoding="utf-8"
    )
    git.text("add", "-A")
    git.text("commit", "-qm", "base")
    git.text("branch", "-M", "main")
    main = git.text("rev-parse", "HEAD")
    map_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "commit": main,
                "entries": {"src/app.py": ["tests/test_app.py"]},
            }
        ),
        encoding="utf-8",
    )
    (root / "good-map.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "commit": main,
                "entries": {"src/app.py": ["tests/test_app.py"]},
            }
        ),
        encoding="utf-8",
    )
    git.text("switch", "-qc", "work")
    (root / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    git.text("add", "-A")
    git.text("commit", "-qm", "change")
    head = git.text("rev-parse", "HEAD")
    original = map_path.read_text(encoding="utf-8")
    map_path.write_text("{", encoding="utf-8")
    holder, release = _hold_slot(root, lane)
    with ThreadPoolExecutor(max_workers=1) as threads:
        try:
            future = threads.submit(run_trigger, root, "task-close", head, base="main")
            _wait_until(lambda: map_path.read_text(encoding="utf-8") == original)
            time.sleep(0.1)
            assert not future.done()
            assert not (root / "ran").exists()
            release.touch()
            run = future.result(timeout=15)
            (outcome,) = run.outcomes
            assert outcome.status == "pass"
            assert (root / "ran").exists()
        finally:
            release.touch()
            if holder.poll() is None:
                _release(holder, release)


def test_invalid_routing_refuses_the_run_before_a_test_starts(tmp_path: Path, lane: Path) -> None:
    del lane
    config = _config(extra='[verification.routing]\npolicy = "random"')
    root, head, _map_path = _impacted_repo(
        tmp_path,
        config=config,
        test_source='from pathlib import Path\n\ndef test_app():\n    Path("ran").touch()\n',
    )

    with pytest.raises(ProjectConfigError, match=r"verification\.routing\.policy"):
        run_trigger(root, "task-close", head, base="main")
    assert not (root / "ran").exists()


def test_timeout_stops_the_local_test_process_and_frees_the_slot(
    tmp_path: Path, lane: Path
) -> None:
    source = (
        "import os, time\nfrom pathlib import Path\n\n"
        "def test_slow():\n"
        "    Path('child.pid').write_text(str(os.getpid()))\n"
        "    time.sleep(30)\n"
    )
    root, head, _map_path = _impacted_repo(
        tmp_path,
        config=_config(test_source=source, check_extra="timeout = 2"),
        test_source=source,
    )

    run = run_trigger(root, "task-close", head, base="main")

    (outcome,) = run.outcomes
    assert outcome.status == "timeout"
    assert outcome.timed_out is True
    assert outcome.reason.startswith("plugin test-impacted exceeded")
    pid = int((root / "child.pid").read_text(encoding="utf-8"))
    _wait_until(lambda: not _pid_alive(pid))
    assert _slot_free(lane)


@pytest.mark.parametrize("worker_signal", [signal.SIGSTOP, signal.SIGKILL])
def test_cancel_stops_pytest_when_the_worker_cannot_stop_it(
    tmp_path: Path, worker_signal: signal.Signals
) -> None:
    source = (
        "import os, time\nfrom pathlib import Path\n\n"
        "def test_slow():\n"
        "    Path('child.tmp').write_text(f'{os.getpid()} {os.getppid()}')\n"
        "    os.replace('child.tmp', 'child.pid')\n"
        "    time.sleep(60)\n"
    )
    runner = LocalRunner()
    handle = runner.start(
        context_for(tmp_path, make_work(tmp_path, {"test_slow.py": source})), lambda: None
    )
    child = tmp_path / "child.pid"
    try:
        _wait_until(child.is_file, timeout=20.0)
        pid, worker = (int(part) for part in child.read_text(encoding="utf-8").split())
        os.kill(worker, worker_signal)
        runner.cancel(handle)
        _wait_until(lambda: not _pid_alive(pid))
        assert not _pid_alive(worker)
    finally:
        if child.is_file():
            pid = int(child.read_text(encoding="utf-8").split()[0])
            if _pid_alive(pid):
                os.kill(pid, signal.SIGKILL)


def test_cancel_stops_the_local_test_process_and_frees_the_slot(tmp_path: Path, lane: Path) -> None:
    source = (
        "import os, time\nfrom pathlib import Path\n\n"
        "def test_slow():\n"
        "    Path('child.pid').write_text(str(os.getpid()))\n"
        "    time.sleep(30)\n"
    )
    root, head, _map_path = _impacted_repo(
        tmp_path,
        config=_config(test_source=source, check_extra="timeout = 60"),
        test_source=source,
    )
    script = """
import signal, sys
from pathlib import Path
from orchestra.conductor.verification.levels import runner
class Cancelled(BaseException):
    pass
def cancelled(signum, frame):
    raise Cancelled
signal.signal(signal.SIGTERM, cancelled)
try:
    runner.run_trigger(Path(sys.argv[1]), "task-close", sys.argv[2], base="main")
except Cancelled:
    pass
"""
    env = dict(os.environ)
    env[budget.LOCK_DIR] = str(lane)
    env.pop(budget.OWNER, None)
    env.pop("ORCHESTRA_PINNED_CODE", None)
    env["PYTHONPATH"] = os.pathsep.join([str(REPO_ROOT), env.get("PYTHONPATH", "")]).rstrip(
        os.pathsep
    )
    process = subprocess.Popen(
        [sys.executable, "-c", script, str(root), head],
        cwd=root,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 15
        while not (root / "child.pid").is_file():
            if process.poll() is not None:
                out, err = process.communicate()
                pytest.fail(f"cancel process exited early: {out}\n{err}")
            if time.monotonic() >= deadline:
                pytest.fail("cancel test did not start its child process")
            time.sleep(0.02)
        pid = int((root / "child.pid").read_text(encoding="utf-8"))
        process.send_signal(signal.SIGTERM)
        out, err = process.communicate(timeout=15)
        assert process.returncode == 0, f"{out}\n{err}"
        _wait_until(lambda: not _pid_alive(pid))
        assert _slot_free(lane)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        child = root / "child.pid"
        if child.is_file():
            try:
                child_pid = int(child.read_text())
            except ValueError:
                child_pid = 0
            if child_pid and _pid_alive(child_pid):
                os.kill(child_pid, signal.SIGKILL)


def test_local_estimates_run_time_from_times_workers_and_machine_speed(
    tmp_path: Path, lane: Path
) -> None:
    times_path = tmp_path / "test-times.json"
    times_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "local": {"tests/test_a.py": 2.0},
                "ci": {"tests/test_b.py": 4.0},
                "speed_samples": [2.0],
            }
        ),
        encoding="utf-8",
    )
    work = TestWork(files=("tests/test_a.py", "tests/test_b.py"), groups=())
    context = replace(
        context_for(tmp_path, work, times_path=times_path),
        workers=4,
        env={**os.environ, budget.LOCK_DIR: str(lane)},
    )

    estimate = LocalRunner().estimate(context)

    assert estimate.reason == ""
    assert estimate.run_s == pytest.approx(3.0)
    assert estimate.queue_s == pytest.approx(0.0)


def test_local_estimate_adds_the_queue_wait_and_is_zero_under_a_parent_slot(
    tmp_path: Path, lane: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    times_path = tmp_path / "test-times.json"
    times_path.write_text(
        json.dumps({"schema_version": 1, "local": {}, "ci": {}, "speed_samples": []}),
        encoding="utf-8",
    )
    work = TestWork(files=("tests/test_a.py",), groups=())
    context = replace(context_for(tmp_path, work, times_path=times_path), workers=1)
    holder, release = _hold_slot(tmp_path, lane)
    try:
        estimate = LocalRunner().estimate(context)
        assert estimate.queue_s is not None and 100.0 <= estimate.queue_s <= 130.0
        monkeypatch.setenv(budget.OWNER, str(holder.pid))
        inherited = LocalRunner().estimate(context)
        assert inherited.queue_s == 0.0
    finally:
        _release(holder, release)


def test_malformed_times_makes_the_estimate_unavailable_and_the_check_still_runs(
    tmp_path: Path, lane: Path
) -> None:
    del lane
    root, head, map_path = _impacted_repo(tmp_path)
    times_path = map_path.with_name(TIMES_FILENAME)
    times_path.write_text("{", encoding="utf-8")

    run = run_trigger(root, "task-close", head, base="main")

    (outcome,) = run.outcomes
    assert outcome.status == "pass"
    assert outcome.runner == "local"
    assert outcome.predicted_queue_s is None
    assert outcome.predicted_run_s is None
    assert outcome.run_s is not None
    assert str(times_path) in outcome.output_tail
    assert f"test times not recorded in {times_path}" in outcome.output_tail


def test_local_records_junit_seconds_and_a_speed_sample(tmp_path: Path, lane: Path) -> None:
    del lane
    root = tmp_path / "records"
    work = make_work(
        root,
        {"tests/test_a.py": ("import time\n\ndef test_a():\n    time.sleep(0.02)\n")},
    )
    times_path = tmp_path / "store" / TIMES_FILENAME
    context = context_for(root, work, times_path=times_path)

    report = run_sync(LocalRunner(), context)

    assert report.run_s > 0
    stored = read_test_times(times_path)
    assert stored.local.get("tests/test_a.py", 0.0) > 0.0
    assert len(stored.speed_samples) == 1
    assert stored.speed_samples[0] > 0.0


def test_local_keeps_a_passing_report_with_invalid_junit_xml(tmp_path: Path, lane: Path) -> None:
    del lane
    root = tmp_path / "invalid-junit"
    root.mkdir()
    argv = (
        sys.executable,
        "-c",
        "import sys; open(sys.argv[1], 'w').write('<not-xml')",
        "{report}",
    )
    work = TestWork(
        files=("tests/test_a.py",),
        groups=(TestGroup(("tests/test_a.py",), argv),),
    )
    times_path = tmp_path / "store" / TIMES_FILENAME
    context = context_for(root, work, times_path=times_path)

    report = run_sync(LocalRunner(), context)

    assert len(report.groups) == 1
    assert report.groups[0].exit_code == 0
    assert report.groups[0].junit == "<not-xml"
    assert not times_path.exists()
    (warning,) = report.warnings
    assert str(times_path) in warning
    assert "not valid XML" in warning


def test_runner_fault_fails_the_check_and_names_the_runner_and_cause(
    tmp_path: Path, lane: Path
) -> None:
    del lane
    config = _config(
        extra='[verify.meta]\nrunner = ["/no/such/orchestra-runner-command", "{tests}", "--junitxml={report}"]'
    )
    root, head, _map_path = _impacted_repo(tmp_path, config=config)

    run = run_trigger(root, "task-close", head, base="main")

    (outcome,) = run.outcomes
    assert outcome.status == "fail"
    assert "runner local failed" in outcome.reason
    assert "orchestra-runner-command" in outcome.reason
    assert not (root / "ran").exists()
