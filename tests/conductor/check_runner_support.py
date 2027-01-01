"""Reusable contract tests for a `conductor.check_runner` adapter."""

from __future__ import annotations

import math
import os
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from orchestra.canon.types import JsonObject
from orchestra.conductor.verification.runners import (
    CheckRunner,
    RunnerContext,
    RunnerEstimate,
    RunnerFault,
    run_runner,
)
from orchestra.tools import CliTool
from orchestra.tools.cli_tool import ProcessHandle
from orchestra.tools.errors import ToolTimeoutError
from orchestra.tuner.plugins.work import RunnerReport, TestGroup, TestWork


def pytest_argv(*files: str) -> tuple[str, ...]:
    return (
        sys.executable,
        "-m",
        "pytest",
        "-p",
        "no:cacheprovider",
        "-q",
        *files,
        "--junitxml={report}",
    )


def make_work(root: Path, files: dict[str, str]) -> TestWork:
    names: list[str] = []
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
        names.append(name)
    groups = tuple(TestGroup((name,), pytest_argv(name)) for name in sorted(names))
    return TestWork(files=tuple(sorted(names)), groups=groups)


def context_for(
    root: Path, work: TestWork, *, config: JsonObject | None = None, times_path: Path | None = None
) -> RunnerContext:
    env = dict(os.environ)
    env.pop("ORCHESTRA_PINNED_CODE", None)
    return RunnerContext(
        root=root,
        work=work,
        config={} if config is None else config,
        env=env,
        workers=2,
        times_path=times_path,
        timeout_s=30.0,
    )


def run_sync(
    adapter: CheckRunner,
    context: RunnerContext,
    *,
    timeout_s: float = 30.0,
) -> RunnerReport:
    admitted: list[bool] = []

    def admit() -> None:
        admitted.append(True)

    driven = run_runner(
        adapter,
        context,
        admit,
        runner_name="contract",
        timeout_s=timeout_s,
    )
    assert driven.timed_out is False
    assert driven.report is not None
    assert admitted == [True]
    return driven.report


def _wait_until(predicate: Callable[[], bool], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    pytest.fail("contract check timed out")


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def run_contract(adapter: CheckRunner, root: Path) -> None:
    """Run every contract case with `adapter` against real small pytest files."""
    root.mkdir(parents=True, exist_ok=True)
    passing = make_work(
        root / "pass",
        {"test_pass_one.py": "def test_one():\n    assert True\n"},
    )
    estimate = adapter.estimate(context_for(root / "pass", passing))
    assert isinstance(estimate, RunnerEstimate)
    if estimate.reason:
        assert estimate.queue_s is None and estimate.run_s is None
    else:
        assert estimate.queue_s is not None and not math.isnan(estimate.queue_s)
        assert estimate.run_s is not None and not math.isnan(estimate.run_s)
    report = run_sync(adapter, context_for(root / "pass", passing))
    assert len(report.groups) == 1
    group = report.groups[0]
    assert group.files == ("test_pass_one.py",)
    assert group.exit_code == 0
    assert "passed" in group.output
    assert "<testcase" in group.junit

    failing = make_work(
        root / "fail",
        {"test_fail_one.py": "def test_one():\n    assert False\n"},
    )
    report = run_sync(adapter, context_for(root / "fail", failing))
    assert len(report.groups) == 1
    group = report.groups[0]
    assert group.exit_code == 1
    assert "FAILED test_fail_one.py::test_one" in group.output
    assert "<failure" in group.junit

    several = make_work(
        root / "several",
        {
            "test_first.py": "def test_first():\n    assert True\n",
            "test_second.py": "def test_second():\n    assert True\n",
        },
    )
    report = run_sync(adapter, context_for(root / "several", several))
    assert [group.files for group in report.groups] == [
        ("test_first.py",),
        ("test_second.py",),
    ]
    assert all(group.exit_code == 0 for group in report.groups)
    assert all("<testcase" in group.junit for group in report.groups)

    sleeping = make_work(
        root / "cancel",
        {
            "test_sleep.py": (
                "import os, time\nfrom pathlib import Path\n"
                "def test_sleep():\n"
                "    Path('child.pid').write_text(str(os.getpid()))\n"
                "    time.sleep(30)\n"
            )
        },
    )
    sleep_root = root / "cancel"
    handle = adapter.start(context_for(sleep_root, sleeping), lambda: None)
    try:
        _wait_until(lambda: (sleep_root / "child.pid").is_file())
        pid = int((sleep_root / "child.pid").read_text())
        adapter.cancel(handle)
        _wait_until(lambda: not _pid_alive(pid), timeout=10.0)
    finally:
        pid_file = sleep_root / "child.pid"
        if pid_file.is_file():
            pid_file.unlink()

    broken = TestWork(
        files=("test_broken.py",),
        groups=(
            TestGroup(
                ("test_broken.py",),
                ("/no/such/orchestra-contract-command", "{report}"),
            ),
        ),
    )
    with pytest.raises(RunnerFault, match=r"runner contract failed: .*"):
        run_sync(adapter, context_for(root / "broken", broken), timeout_s=10.0)


@dataclass
class _Handle:
    root: Path
    work: TestWork
    directory: Path
    current: int = 0
    process: ProcessHandle | None = None
    output_path: Path | None = None
    report_path: Path | None = None
    reports: list[tuple[tuple[str, ...], int, str, str]] = field(default_factory=list)
    run_s: float = 0.0
    started: float = 0.0
    finished: bool = False


class ContractRunner:
    """A small test-only adapter that runs groups directly in the check process."""

    def estimate(self, context: RunnerContext) -> RunnerEstimate:
        del context
        return RunnerEstimate(queue_s=0.0, run_s=0.0)

    def start(self, context: RunnerContext, admit: Callable[[], None]) -> object:
        admit()
        directory = Path(tempfile.mkdtemp(prefix="contract-runner-"))
        handle = _Handle(context.root, context.work, directory, started=time.monotonic())
        self._launch(handle)
        return handle

    def _launch(self, handle: _Handle) -> None:
        if handle.current >= len(handle.work.groups):
            handle.finished = True
            handle.run_s = time.monotonic() - handle.started
            return
        group = handle.work.groups[handle.current]
        report = handle.directory / f"report-{handle.current}.xml"
        report.write_text("", encoding="utf-8")
        output = handle.directory / f"output-{handle.current}.log"
        argv = [part.replace("{report}", str(report)) for part in group.argv]
        with output.open("wb") as sink:
            process = CliTool(handle.root).start_process(
                argv,
                cwd=handle.root,
                env=dict(os.environ),
                stdout=sink,
            )
        handle.process = process
        handle.output_path = output
        handle.report_path = report

    def poll(self, handle: object) -> bool:
        if not isinstance(handle, _Handle):
            raise TypeError("contract runner received an unknown handle")
        if handle.finished:
            return True
        assert handle.process is not None
        if handle.process.returncode is None:
            return False
        group = handle.work.groups[handle.current]
        output = (
            handle.output_path.read_text(encoding="utf-8", errors="replace")
            if handle.output_path is not None and handle.output_path.is_file()
            else ""
        )
        junit = (
            handle.report_path.read_text(encoding="utf-8", errors="replace")
            if handle.report_path is not None and handle.report_path.is_file()
            else ""
        )
        code = handle.process.returncode
        handle.reports.append((group.files, code, output, junit))
        if code != 0:
            handle.finished = True
            handle.run_s = time.monotonic() - handle.started
            return True
        handle.current += 1
        self._launch(handle)
        return handle.finished

    def collect(self, handle: object) -> RunnerReport:
        if not isinstance(handle, _Handle):
            raise TypeError("contract runner received an unknown handle")
        from orchestra.tuner.plugins.work import GroupReport

        report = RunnerReport(
            groups=tuple(
                GroupReport(files, code, output, junit)
                for files, code, output, junit in handle.reports
            ),
            run_s=handle.run_s,
        )
        self._cleanup(handle)
        return report

    def cancel(self, handle: object) -> None:
        if not isinstance(handle, _Handle):
            raise TypeError("contract runner received an unknown handle")
        process = handle.process
        if process is not None and process.returncode is None:
            process.terminate_group()
            try:
                process.wait(timeout=3.0)
            except ToolTimeoutError:
                process.kill_group()
                process.wait(timeout=3.0)
        self._cleanup(handle)

    def _cleanup(self, handle: _Handle) -> None:
        import shutil

        shutil.rmtree(handle.directory, ignore_errors=True)
