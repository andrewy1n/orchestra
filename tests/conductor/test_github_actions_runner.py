from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import pytest
from canon_support import make_project
from check_runner_support import (
    context_for,
    make_work,
    pytest_argv,
    run_contract,
    run_sync,
)

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.workspace import data_dir
from orchestra.conductor.verification.levels import budget, run_trigger
from orchestra.conductor.verification.runners import run_runner
from orchestra.conductor.verification.runners.base import RunnerContext, RunnerEstimate, RunnerFault
from orchestra.conductor.verification.runners.github_actions import (
    GitHubActionsRunner,
    plan_remote_jobs,
)
from orchestra.conductor.verification.runners.local import LocalRunner
from orchestra.tools import Git
from orchestra.tuner.plugins.work import RunnerReport, TestGroup, TestWork
from orchestra.tuner.selection.coverage_map import MAP_FILENAME
from orchestra.tuner.selection.durations import (
    TIMES_FILENAME,
    read_test_times,
)
from orchestra.tuner.selection.durations import TestTimes as RecordedTimes
from tests.conductor.fake_actions import FakeActions

REPO_ROOT = Path(__file__).resolve().parents[2]


def _config(
    *,
    workflow: str = ".github/workflows/remote-checks.yml",
    secrets_scan: list[str] | None = None,
    remote: str = "origin",
    max_groups: int = 2,
    workers: int = 2,
    overhead_s: float = 1.0,
    repository: str | None = None,
) -> JsonObject:
    scan: list[JsonValue] = []
    for part in ["true"] if secrets_scan is None else secrets_scan:
        scan.append(part)
    config: JsonObject = {
        "workflow": workflow,
        "secrets_scan": scan,
        "remote": remote,
        "max_groups": max_groups,
        "workers": workers,
        "overhead_s": overhead_s,
    }
    if repository is not None:
        config["repository"] = repository
    return config


def _remote_repo(
    tmp_path: Path,
    files: dict[str, str],
) -> tuple[FakeActions, Path, TestWork]:
    fake = FakeActions(tmp_path / "actions")
    root = tmp_path / "repo"
    work = make_work(root, files)
    fake.init_repo(root)
    return fake, root, work


def _runner_context(
    root: Path,
    work: TestWork,
    *,
    config: JsonObject | None = None,
    times_path: Path | None = None,
    live_output: Path | None = None,
) -> RunnerContext:
    return replace(
        context_for(
            root, work, config=_config() if config is None else config, times_path=times_path
        ),
        live_output=live_output,
    )


def _run_fault(
    tmp_path: Path,
    fake: FakeActions,
    root: Path,
    work: TestWork,
    context: RunnerContext,
    *,
    runner: GitHubActionsRunner | None = None,
    timeout_s: float = 30.0,
) -> RunnerFault:
    del tmp_path, fake
    with pytest.raises(RunnerFault) as raised:
        run_runner(
            runner or GitHubActionsRunner(),
            context,
            lambda: None,
            runner_name="remote",
            timeout_s=timeout_s,
        )
    return raised.value


def test_github_actions_runner_is_registered() -> None:
    from orchestra.canon.extensions import resolve_plugin

    factory = resolve_plugin("conductor.check_runner", "github-actions").load()
    assert callable(factory)
    adapter = factory()
    assert isinstance(adapter, GitHubActionsRunner)


def test_github_actions_runner_passes_the_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)

    def setup(case_root: Path) -> None:
        fake.set_async(case_root.name == "cancel")
        fake.init_repo(case_root)

    run_contract(
        GitHubActionsRunner(),
        tmp_path / "contract",
        setup=setup,
        config=_config(),
        expect_slot=False,
    )
    assert set(fake.remote_branches()) == {"main"}


def test_remote_report_names_failures_of_every_group_but_local_stops_at_the_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)
    files = {
        "test_first.py": "def test_first_failure():\n    assert False\n",
        "test_second.py": "def test_second_failure():\n    assert False\n",
    }
    fake, root, work = _remote_repo(tmp_path, files)
    remote = run_sync(
        GitHubActionsRunner(),
        _runner_context(root, work),
        expect_slot=False,
    )
    local = run_sync(
        LocalRunner(),
        context_for(root, work),
    )

    assert len(local.groups) == 1
    assert len(remote.groups) == 2
    assert [group.files for group in remote.groups] == [
        ("test_first.py",),
        ("test_second.py",),
    ]
    assert all(group.exit_code == 1 for group in remote.groups)
    assert "FAILED test_first.py::test_first_failure" in remote.groups[0].output
    assert "FAILED test_second.py::test_second_failure" in remote.groups[1].output
    assert "<failure" in remote.groups[0].junit
    assert "<failure" in remote.groups[1].junit
    assert set(fake.remote_branches()) == {"main"}


def test_failed_push_is_a_fault_and_leaves_no_temporary_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)
    fake, root, work = _remote_repo(tmp_path, {"test_a.py": "def test_a():\n    assert True\n"})
    hook = fake.remote / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    hook.chmod(0o755)

    fault = _run_fault(tmp_path, fake, root, work, _runner_context(root, work))

    assert "push" in fault.cause_text
    assert set(fake.remote_branches()) == {"main"}


def test_failed_dispatch_is_a_fault_and_deletes_the_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)
    fake, root, work = _remote_repo(tmp_path, {"test_a.py": "def test_a():\n    assert True\n"})
    fake.set_fault("dispatch", True)

    fault = _run_fault(
        tmp_path,
        fake,
        root,
        work,
        _runner_context(root, work),
        runner=GitHubActionsRunner(run_lookup_limit_s=0.0),
    )

    assert "dispatch failed" in fault.cause_text
    assert set(fake.remote_branches()) == {"main"}


@pytest.mark.parametrize("fault_name", ["hide_run", "queued_run"])
def test_a_run_that_does_not_start_before_the_limit_is_a_fault(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, fault_name: str
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)
    fake, root, work = _remote_repo(tmp_path, {"test_a.py": "def test_a():\n    assert True\n"})
    fake.set_fault(fault_name, True)
    ticks = [0.0]

    def clock() -> float:
        ticks[0] += 100.0
        return ticks[0]

    runner = GitHubActionsRunner(
        clock=clock,
        start_limit_s=300.0,
        poll_interval_s=10.0,
        max_poll_failures=3,
        run_lookup_limit_s=0.0,
    )
    fault = _run_fault(
        tmp_path,
        fake,
        root,
        work,
        _runner_context(root, work),
        runner=runner,
    )

    assert "did not start within 300s" in fault.cause_text
    assert set(fake.remote_branches()) == {"main"}


def test_cancelled_run_is_a_fault_with_its_cause(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)
    fake, root, work = _remote_repo(tmp_path, {"test_a.py": "def test_a():\n    assert True\n"})
    fake.set_fault("cancelled_run", True)

    fault = _run_fault(tmp_path, fake, root, work, _runner_context(root, work))

    assert "cancelled" in fault.cause_text
    assert set(fake.remote_branches()) == {"main"}


def test_failed_job_is_a_fault_that_names_the_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)
    fake, root, work = _remote_repo(tmp_path, {"test_a.py": "def test_a():\n    assert True\n"})
    fake.set_fault("job_fail", True)

    fault = _run_fault(tmp_path, fake, root, work, _runner_context(root, work))

    assert "remote job failed" in fault.cause_text
    assert "group-0" in fault.cause_text
    assert set(fake.remote_branches()) == {"main"}


@pytest.mark.parametrize("damage", ["missing_artifact", "incomplete_result", "signal_exit"])
def test_missing_or_damaged_result_is_a_partial_result_never_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, damage: str
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)
    fake, root, work = _remote_repo(tmp_path, {"test_a.py": "def test_a():\n    assert True\n"})
    fake.set_fault(damage, True)

    fault = _run_fault(tmp_path, fake, root, work, _runner_context(root, work))

    assert "remote" in fault.cause_text
    assert set(fake.remote_branches()) == {"main"}


def test_poll_accepts_a_few_failed_requests_then_faults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)
    fake, root, work = _remote_repo(tmp_path, {"test_a.py": "def test_a():\n    assert True\n"})
    fake.set_fault("list_failures", 3)
    runner = GitHubActionsRunner(poll_interval_s=0.0, max_poll_failures=3)

    report = run_sync(
        runner,
        _runner_context(root, work),
        expect_slot=False,
    )

    assert report.groups[0].exit_code == 0
    fake.set_fault("list_failures", 4)
    with pytest.raises(RunnerFault) as raised:
        run_sync(
            runner,
            _runner_context(root, work),
            expect_slot=False,
        )
    assert "GitHub request failed" in raised.value.cause_text
    assert set(fake.remote_branches()) == {"main"}


def _scanner(tmp_path: Path, log: Path) -> list[str]:
    script = tmp_path / "scan.py"
    script.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        "log = Path(sys.argv[2])\n"
        "with log.open('a', encoding='utf-8') as stream:\n"
        "    stream.write('root=' + sys.argv[1] + '\\n')\n"
        "found = False\n"
        "for path in sorted(Path('.').rglob('*')):\n"
        "    if not path.is_file():\n"
        "        continue\n"
        "    text = path.read_text(encoding='utf-8', errors='replace')\n"
        "    with log.open('a', encoding='utf-8') as stream:\n"
        "        stream.write(path.as_posix() + '\\n' + text + '\\n')\n"
        "    if 'SECRET_TOKEN' in text:\n"
        "        found = True\n"
        "if found:\n"
        "    print('SCAN-OUTPUT-MARKER finding')\n"
        "    raise SystemExit(1)\n",
        encoding="utf-8",
    )
    return [sys.executable, str(script), "{root}", str(log)]


def test_secrets_scan_finds_a_secret_removed_by_a_later_commit_and_stops_the_push(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    git = Git(root)
    git.text("init", "-q")
    git.text("config", "user.email", "test@example.com")
    git.text("config", "user.name", "test")
    (root / "app.py").write_text("x = 1\n", encoding="utf-8")
    git.text("add", "-A")
    git.text("commit", "-qm", "base")
    git.text("branch", "-M", "main")
    fake.init_repo(root)
    (root / "notes.txt").write_text("SECRET_TOKEN here\n", encoding="utf-8")
    git.text("add", "-A")
    git.text("commit", "-qm", "add secret")
    (root / "notes.txt").unlink()
    git.text("add", "-A")
    git.text("commit", "-qm", "remove secret")
    work = TestWork(
        files=("test_a.py",), groups=(TestGroup(("test_a.py",), pytest_argv("test_a.py")),)
    )
    log = tmp_path / "scanner.log"
    live = tmp_path / "live.log"
    context = _runner_context(
        root,
        work,
        config=_config(secrets_scan=_scanner(tmp_path, log)),
        live_output=live,
    )

    fault = _run_fault(tmp_path, fake, root, work, context)

    assert "secrets scan exited with code 1" in fault.cause_text
    assert "SCAN-OUTPUT-MARKER" not in fault.cause_text
    assert "SCAN-OUTPUT-MARKER" in live.read_text(encoding="utf-8")
    assert set(fake.remote_branches()) == {"main"}
    text = log.read_text(encoding="utf-8")
    assert "SECRET_TOKEN" in text
    assert f"root={root}" in text


def test_secrets_scan_finds_a_secret_in_a_commit_message_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)
    root = tmp_path / "repo"
    root.mkdir()
    git = Git(root)
    git.text("init", "-q")
    git.text("config", "user.email", "test@example.com")
    git.text("config", "user.name", "test")
    (root / "app.py").write_text("x = 1\n", encoding="utf-8")
    git.text("add", "-A")
    git.text("commit", "-qm", "base")
    git.text("branch", "-M", "main")
    fake.init_repo(root)
    (root / "app.py").write_text("x = 2\n", encoding="utf-8")
    git.text("add", "-A")
    git.text("commit", "-qm", "add SECRET_TOKEN in the message")
    work = TestWork(
        files=("test_a.py",), groups=(TestGroup(("test_a.py",), pytest_argv("test_a.py")),)
    )
    log = tmp_path / "scanner.log"
    live = tmp_path / "live.log"
    context = _runner_context(
        root,
        work,
        config=_config(secrets_scan=_scanner(tmp_path, log)),
        live_output=live,
    )

    fault = _run_fault(tmp_path, fake, root, work, context)

    assert "secrets scan exited with code 1" in fault.cause_text
    assert "SECRET_TOKEN" in log.read_text(encoding="utf-8")
    assert set(fake.remote_branches()) == {"main"}


@pytest.mark.parametrize(
    ("scan", "needle"),
    [
        ([], "secrets_scan"),
        (["/no/such/orchestra-secrets-scanner"], "orchestra-secrets-scanner"),
    ],
)
def test_empty_or_missing_secrets_scan_is_a_fault_and_pushes_nothing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    scan: list[str],
    needle: str,
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)
    fake, root, work = _remote_repo(tmp_path, {"test_a.py": "def test_a():\n    assert True\n"})
    context = _runner_context(root, work, config=_config(secrets_scan=scan))

    fault = _run_fault(tmp_path, fake, root, work, context)

    assert needle in fault.cause_text
    assert set(fake.remote_branches()) == {"main"}


def test_start_deletes_only_old_temporary_branches_and_collect_deletes_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)
    fake, root, work = _remote_repo(tmp_path, {"test_a.py": "def test_a():\n    assert True\n"})
    head = Git(root).head()
    now = int(time.time())
    old = f"orchestra-remote/{now - 7 * 3600}-old"
    fresh = f"orchestra-remote/{now}-fresh"
    fake.create_remote_branch(old, head)
    fake.create_remote_branch(fresh, head)
    fake.create_remote_branch("feature/keep", head)

    report = run_sync(
        GitHubActionsRunner(wall_clock=lambda: now),
        _runner_context(root, work),
        expect_slot=False,
    )

    assert report.groups[0].exit_code == 0
    branches = set(fake.remote_branches())
    assert old not in branches
    assert fresh in branches
    assert "feature/keep" in branches
    assert "main" in branches
    assert len(branches) == 3


def test_branch_delete_failure_keeps_the_verdict_and_a_later_start_deletes_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)
    fake, root, work = _remote_repo(tmp_path, {"test_a.py": "def test_a():\n    assert True\n"})
    hook = fake.remote / "hooks" / "pre-receive"
    hook.write_text(
        '#!/bin/sh\nwhile read old new ref; do\n  if [ "$new" = 0000000000000000000000000000000000000000 ]; then\n    exit 1\n  fi\ndone\n',
        encoding="utf-8",
    )
    hook.chmod(0o755)
    report = run_sync(
        GitHubActionsRunner(),
        _runner_context(root, work),
        expect_slot=False,
    )
    assert report.groups[0].exit_code == 0
    left = [name for name in fake.remote_branches() if name.startswith("orchestra-remote/")]
    assert len(left) == 1
    assert f"cannot delete branch {left[0]}" in capsys.readouterr().err
    hook.unlink()
    later = time.time() + 7 * 3600
    run_sync(
        GitHubActionsRunner(wall_clock=lambda: later),
        _runner_context(root, work),
        expect_slot=False,
    )
    assert not any(name.startswith("orchestra-remote/") for name in fake.remote_branches())


def test_hung_secrets_scan_is_bounded_by_the_check_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake, root, work = _remote_repo(tmp_path, {"test_a.py": "def test_a():\n    assert True\n"})
    fake.install(monkeypatch)
    finished = tmp_path / "scan-finished"
    script = f"import time; time.sleep(10); open({str(finished)!r}, 'w').close()"
    hang = [sys.executable, "-c", script]
    context = _runner_context(root, work, config=_config(secrets_scan=hang))

    driven = run_runner(
        GitHubActionsRunner(),
        context,
        lambda: None,
        runner_name="remote",
        timeout_s=0.5,
    )

    assert not finished.exists()
    assert driven.timed_out is True
    assert driven.report is None
    assert set(fake.remote_branches()) == {"main"}


def _remote_hook(fake: FakeActions, name: str, *, on_delete: bool, seconds: int) -> None:
    comparison = "=" if on_delete else "!="
    hook = fake.remote / "hooks" / name
    hook.write_text(
        "#!/bin/sh\nwhile read old new ref; do\n"
        f'  if [ "$new" {comparison} {"0" * 40} ]; then sleep {seconds}; fi\ndone\n',
        encoding="utf-8",
    )
    hook.chmod(0o755)


def test_push_that_times_out_after_the_remote_accepted_it_leaves_no_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake, root, work = _remote_repo(tmp_path, {"test_a.py": "def test_a():\n    assert True\n"})
    fake.install(monkeypatch)
    _remote_hook(fake, "post-receive", on_delete=False, seconds=6)

    fault = _run_fault(
        tmp_path,
        fake,
        root,
        work,
        _runner_context(root, work),
        runner=GitHubActionsRunner(call_timeout_s=3.0),
    )

    assert "timed out" in fault.cause_text
    assert set(fake.remote_branches()) == {"main"}


def test_slow_cleanup_of_old_branches_stops_at_the_check_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake, root, work = _remote_repo(tmp_path, {"test_a.py": "def test_a():\n    assert True\n"})
    fake.install(monkeypatch)
    head = Git(root).head()
    old = int(time.time()) - 7 * 3600
    for index in range(8):
        fake.create_remote_branch(f"orchestra-remote/{old}-{index}", head)
    _remote_hook(fake, "pre-receive", on_delete=True, seconds=2)

    driven = run_runner(
        GitHubActionsRunner(),
        _runner_context(root, work),
        lambda: None,
        runner_name="remote",
        timeout_s=3.0,
    )

    assert driven.timed_out is True
    assert any(name.startswith(f"orchestra-remote/{old}-") for name in fake.remote_branches())
    assert fake.runs() == {}


def test_run_time_covers_the_whole_remote_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake, root, work = _remote_repo(tmp_path, {"test_a.py": "def test_a():\n    assert True\n"})
    fake.install(monkeypatch)
    scan = [sys.executable, "-c", "import time; time.sleep(3)"]

    report = run_sync(
        GitHubActionsRunner(),
        _runner_context(root, work, config=_config(secrets_scan=scan)),
        expect_slot=False,
    )

    assert report.run_s >= 3.0


def test_timeout_cancels_the_remote_run_and_removes_the_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)
    source = "import time\n\ndef test_slow():\n    time.sleep(30)\n"
    fake, root, work = _remote_repo(tmp_path, {"test_slow.py": source})
    fake.set_async(True)
    context = _runner_context(root, work)
    driven = run_runner(
        GitHubActionsRunner(),
        context,
        lambda: None,
        runner_name="remote",
        timeout_s=1.0,
    )
    assert driven.timed_out is True
    assert driven.report is None
    runs = fake.runs()
    assert len(runs) == 1
    (run,) = runs.values()
    assert isinstance(run, dict)
    assert run["conclusion"] == "cancelled"
    assert set(fake.remote_branches()) == {"main"}


def test_cancel_cancels_the_remote_run_and_removes_the_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)
    fake, root, work = _remote_repo(
        tmp_path,
        {"test_slow.py": "import time\n\ndef test_slow():\n    time.sleep(30)\n"},
    )
    fake.set_async(True)
    runner = GitHubActionsRunner()
    handle = runner.start(_runner_context(root, work), lambda: None)
    runner.cancel(handle)
    runs = fake.runs()
    (run,) = runs.values()
    assert isinstance(run, dict)
    assert run["conclusion"] == "cancelled"
    assert set(fake.remote_branches()) == {"main"}


_SLOW_TEST = {"test_slow.py": "import time\n\ndef test_slow():\n    time.sleep(30)\n"}


def _conclusions(fake: FakeActions) -> list[object]:
    return [run["conclusion"] for run in fake.runs().values() if isinstance(run, dict)]


def test_cancel_stops_a_run_that_github_lists_late(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake, root, work = _remote_repo(tmp_path, _SLOW_TEST)
    fake.install(monkeypatch)
    fake.set_async(True)
    runner = GitHubActionsRunner()
    handle = runner.start(_runner_context(root, work), lambda: None)
    fake.set_fault("hidden_lists", 2)

    runner.cancel(handle)

    assert _conclusions(fake) == ["cancelled"]
    assert set(fake.remote_branches()) == {"main"}


def test_failed_start_stops_an_accepted_run_that_github_lists_late(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake, root, work = _remote_repo(tmp_path, _SLOW_TEST)
    fake.install(monkeypatch)
    fake.set_async(True)
    fake.set_fault("dispatch_reply_lost", True)
    fake.set_fault("hidden_lists", 2)

    fault = _run_fault(tmp_path, fake, root, work, _runner_context(root, work))

    assert "dispatch reply lost" in fault.cause_text
    assert _conclusions(fake) == ["cancelled"]
    assert set(fake.remote_branches()) == {"main"}


class _LateCollectRunner:
    """A runner whose collect uses more than the check time limit."""

    def __init__(self, *, fails: bool) -> None:
        self.now = 0.0
        self.cancelled = False
        self._fails = fails

    def clock(self) -> float:
        return self.now

    def estimate(self, context: RunnerContext) -> RunnerEstimate:
        del context
        return RunnerEstimate(queue_s=0.0, run_s=0.0)

    def start(self, context: RunnerContext, admit: Callable[[], None]) -> object:
        del context, admit
        return object()

    def poll(self, handle: object) -> bool:
        del handle
        return True

    def collect(self, handle: object) -> RunnerReport:
        del handle
        self.now = 11.0
        if self._fails:
            raise RuntimeError("download stopped")
        return RunnerReport(groups=(), run_s=1.0)

    def cancel(self, handle: object) -> None:
        del handle
        self.cancelled = True


@pytest.mark.parametrize("fails", [False, True])
def test_a_collect_that_passes_the_time_limit_ends_as_a_timeout(
    tmp_path: Path, fails: bool
) -> None:
    runner = _LateCollectRunner(fails=fails)

    driven = run_runner(
        runner,
        _runner_context(tmp_path, TestWork(files=(), groups=())),
        lambda: None,
        runner_name="late",
        timeout_s=10.0,
        clock=runner.clock,
    )

    assert driven.timed_out is True
    assert driven.report is None
    assert driven.run_s == 11.0
    assert runner.cancelled is fails


def test_slow_result_download_ends_as_a_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake, root, work = _remote_repo(tmp_path, {"test_a.py": "def test_a():\n    assert True\n"})
    fake.install(monkeypatch)
    fake.set_fault("download_seconds", 15)

    driven = run_runner(
        GitHubActionsRunner(),
        _runner_context(root, work),
        lambda: None,
        runner_name="remote",
        timeout_s=10.0,
    )

    assert driven.timed_out is True
    assert driven.report is None
    assert set(fake.remote_branches()) == {"main"}


def test_estimate_adds_overhead_to_the_slowest_group_from_recorded_times(
    tmp_path: Path,
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    git = Git(root)
    git.text("init", "-q")
    git.text("config", "user.email", "test@example.com")
    git.text("config", "user.name", "test")
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    git.text("add", "-A")
    git.text("commit", "-qm", "base")
    times_path = tmp_path / "times.json"
    times_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "local": {"a.py": 40.0, "b.py": 20.0, "c.py": 60.0},
                "ci": {"a.py": 100.0, "b.py": 5.0, "c.py": 60.0},
                "speed_samples": [],
            }
        ),
        encoding="utf-8",
    )
    work = TestWork(
        files=("a.py", "b.py", "c.py"),
        groups=tuple(TestGroup((name,), pytest_argv(name)) for name in ("a.py", "b.py", "c.py")),
    )
    times = read_test_times(times_path)
    assert times.remote_seconds_of("a.py") == 100.0
    assert times.remote_seconds_of("b.py") == 50.0
    assert times.remote_seconds_of("c.py") == 60.0
    assert RecordedTimes({}, {}).remote_seconds_of("missing.py") == 1.0

    estimate = GitHubActionsRunner().estimate(
        _runner_context(
            root,
            work,
            config=_config(workers=2, max_groups=2, overhead_s=90.0),
            times_path=times_path,
        )
    )

    assert estimate.remote is True
    assert estimate.queue_s == 0.0
    assert estimate.run_s == pytest.approx(145.0)
    jobs = plan_remote_jobs(
        work,
        {name: times.remote_seconds_of(name) for name in work.files},
        workers=2,
        max_groups=2,
    )
    assert len(jobs) == 2


def test_estimate_is_unavailable_for_a_dirty_worktree(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    git = Git(root)
    git.text("init", "-q")
    git.text("config", "user.email", "test@example.com")
    git.text("config", "user.name", "test")
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    git.text("add", "-A")
    git.text("commit", "-qm", "base")
    (root / "untracked.txt").write_text("dirty\n", encoding="utf-8")
    work = TestWork(files=("a.py",), groups=(TestGroup(("a.py",), pytest_argv("a.py")),))

    estimate = GitHubActionsRunner().estimate(context_for(root, work, config=_config()))

    assert estimate.reason
    assert "worktree" in estimate.reason
    assert estimate.run_s is None and estimate.queue_s is None


def test_estimate_is_unavailable_for_a_malformed_times_file(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    git = Git(root)
    git.text("init", "-q")
    git.text("config", "user.email", "test@example.com")
    git.text("config", "user.name", "test")
    (root / "a.py").write_text("x = 1\n", encoding="utf-8")
    git.text("add", "-A")
    git.text("commit", "-qm", "base")
    times_path = tmp_path / TIMES_FILENAME
    times_path.write_text("{", encoding="utf-8")
    work = TestWork(files=("a.py",), groups=(TestGroup(("a.py",), pytest_argv("a.py")),))

    estimate = GitHubActionsRunner().estimate(
        context_for(root, work, config=_config(), times_path=times_path)
    )

    assert estimate.reason
    assert str(times_path) in estimate.reason


def test_complete_remote_run_replaces_ci_seconds_and_keeps_local_and_speed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)
    fake, root, work = _remote_repo(
        tmp_path,
        {"test_a.py": "import time\n\ndef test_a():\n    time.sleep(0.05)\n"},
    )
    times_path = tmp_path / "times.json"
    times_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "local": {"test_a.py": 10.0},
                "ci": {},
                "speed_samples": [1.5],
            }
        ),
        encoding="utf-8",
    )
    run_sync(
        GitHubActionsRunner(),
        _runner_context(root, work, times_path=times_path),
        expect_slot=False,
    )
    stored = read_test_times(times_path)
    assert stored.local["test_a.py"] == 10.0
    assert stored.ci["test_a.py"] > 0.0
    assert stored.speed_samples == (1.5,)


def test_remote_verdict_stays_when_times_cannot_be_stored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)
    fake, root, work = _remote_repo(tmp_path, {"test_a.py": "def test_a():\n    assert True\n"})
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    times_path = locked / "times.json"

    try:
        report = run_sync(
            GitHubActionsRunner(),
            _runner_context(root, work, times_path=times_path),
            expect_slot=False,
        )
    finally:
        locked.chmod(0o700)

    assert report.groups[0].exit_code == 0
    (warning,) = report.warnings
    assert f"test times not recorded in {times_path}" in warning


def test_start_with_an_unreadable_times_file_is_a_fault_that_names_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = FakeActions(tmp_path / "actions")
    fake.install(monkeypatch)
    fake, root, work = _remote_repo(tmp_path, {"test_a.py": "def test_a():\n    assert True\n"})
    times_path = tmp_path / "times.json"
    times_path.write_text("{", encoding="utf-8")
    context = _runner_context(root, work, times_path=times_path)

    fault = _run_fault(tmp_path, fake, root, work, context)

    assert str(times_path) in fault.cause_text
    assert set(fake.remote_branches()) == {"main"}


def _hold_slot(tmp_path: Path, lane: Path) -> tuple[subprocess.Popen[str], Path]:
    ready = tmp_path / "holder-ready"
    release = tmp_path / "holder-release"
    script = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "from orchestra.conductor.verification.levels import budget\n"
        "ready, release = Path(sys.argv[1]), Path(sys.argv[2])\n"
        "with budget.verification_slot('holder'):\n"
        "    ready.write_text('1')\n"
        "    while not release.exists():\n"
        "        time.sleep(0.01)\n"
    )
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
    deadline = time.monotonic() + 10
    while not ready.is_file():
        if time.monotonic() >= deadline:
            process.kill()
            pytest.fail("slot holder did not start")
        time.sleep(0.02)
    return process, release


def _release_slot(process: subprocess.Popen[str], release: Path) -> None:
    release.touch()
    process.wait(timeout=10)
    out, err = process.communicate(timeout=1)
    assert process.returncode == 0, f"{out}\n{err}"


def _release_actions_config(extra: str = "") -> str:
    return (
        "[verify.unit]\n"
        f"runner = {json.dumps([sys.executable, '-m', 'pytest', '-p', 'no:cacheprovider', '-q', '{tests}', '--junitxml={report}'])}\n"
        "\n[verify.test-impacted]\n"
        'base = "main"\n'
        'source_roots = ["src"]\n'
        'full_suite = ["full"]\n'
        "max_map_age_days = 14\n"
        'batches = [["tests"]]\n'
        "\n[checks.full]\n"
        'kind = "dynamic"\n'
        'command = "true"\n'
        "\n[checks.test-impacted]\n"
        'kind = "dynamic"\n'
        'plugin = "test-impacted"\n'
        "timeout = 60\n"
        "\n[levels.task]\n"
        'trigger = "task-close"\n'
        "budget = 60\n"
        'checks = ["test-impacted"]\n'
        "\n[verification.runners.remote]\n"
        'adapter = "github-actions"\n'
        "[verification.runners.remote.config]\n"
        'workflow = ".github/workflows/remote-checks.yml"\n'
        'secrets_scan = ["true"]\n'
        "overhead_s = 1\n"
        "workers = 2\n"
        "max_groups = 2\n"
        "\n[verification.routing]\n"
        'pool = ["local", "remote"]\n'
        'policy = "fastest"\n' + extra
    )


def test_a_long_check_routes_to_remote_while_a_busy_slot_holder_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lane = tmp_path / "lane"
    monkeypatch.setenv(budget.LOCK_DIR, str(lane))
    monkeypatch.delenv(budget.OWNER, raising=False)
    fake = FakeActions(tmp_path / "actions")
    project = make_project(tmp_path / "project")
    root = tmp_path / "project"
    git = Git(root)
    (root / "src").mkdir(exist_ok=True)
    (root / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (root / "tests").mkdir(exist_ok=True)
    (root / "tests" / "test_app.py").write_text(
        "import time\n\ndef test_app():\n    time.sleep(1.0)\n    assert True\n",
        encoding="utf-8",
    )
    (root / "orchestra.toml").write_text(_release_actions_config(), encoding="utf-8")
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
    (root / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    git.text("add", "-A")
    git.text("commit", "-qm", "change")
    head = git.text("rev-parse", "HEAD")
    fake.init_repo(root)
    fake.install(monkeypatch)
    holder, release = _hold_slot(tmp_path, lane)
    with ThreadPoolExecutor(max_workers=1) as threads:
        try:
            future = threads.submit(run_trigger, root, "task-close", head, base="main")
            run = future.result(timeout=30)
            (outcome,) = run.outcomes
            assert outcome.status == "pass"
            assert outcome.runner == "remote"
            assert holder.poll() is None
            output = json.loads(outcome.output_tail)
            routing = {entry["runner"]: entry for entry in output["routing"]}
            assert routing["remote"]["address"].startswith("https://github.com/")
        finally:
            _release_slot(holder, release)
    assert set(fake.remote_branches()) == {"main"}
