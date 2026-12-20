from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

import pytest
from deliver_run_support import Call, FakeRunner, start_run, write_tasks
from deliver_support import git, make_world

from orchestra.canon.project import Project
from orchestra.conductor.verification.repair_pass import phase_repair_passes
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.verify_loop import verify
from orchestra.tools.git import Git

NODE = "test_preexisting.py::test_broken"
TASK_CHECKS = f"""
[checks.preexisting]
kind = "static"
command = '''printf 'FAILED {NODE} - already failed\\n'; exit 1'''

[levels.task]
trigger = "task-close"
budget = 60
checks = ["preexisting"]
"""
MIXED_TASK_CHECKS = f"""
[checks.clean]
kind = "static"
command = "test ! -e BROKEN"

[checks.preexisting]
kind = "static"
command = '''printf 'FAILED {NODE} - already failed\\n'; exit 1'''

[levels.task]
trigger = "task-close"
budget = 60
checks = ["clean", "preexisting"]
"""
PHASE_CHECKS = f"""
[deliver]
poll_interval_s = 1

[checks.ok]
kind = "static"
command = "true"

[checks.preexisting]
kind = "static"
command = '''printf 'FAILED {NODE} - already failed\\n'; exit 1'''

[checks.review]
kind = "review"
plugin = "review"
gate = "block"

[levels.task]
trigger = "task-close"
budget = 60
checks = ["ok"]

[levels.phase]
trigger = "phase-verify"
budget = 120
checks = ["preexisting", "review"]
"""
MIXED_PHASE_CHECKS = f"""
[deliver]
poll_interval_s = 1

[checks.ok]
kind = "static"
command = "true"

[checks.clean]
kind = "static"
command = "test ! -e BROKEN"

[checks.preexisting]
kind = "static"
command = '''printf 'FAILED {NODE} - already failed\\n'; exit 1'''

[checks.review]
kind = "review"
plugin = "review"
gate = "block"

[levels.task]
trigger = "task-close"
budget = 60
checks = ["ok"]

[levels.phase]
trigger = "phase-verify"
budget = 120
checks = ["clean", "preexisting", "review"]
"""


def _stub_uv(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    uv = tmp_path / "uv"
    uv.write_text(
        f"""#!/bin/sh
test "$1 $2 $3" = 'run --frozen pytest' || exit 2
shift 3
exec {shlex.quote(sys.executable)} -m pytest "$@"
""",
        encoding="utf-8",
    )
    uv.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("PYTEST_DISABLE_PLUGIN_AUTOLOAD", "1")
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)


def _world(tmp_path: Path, config: str) -> tuple[Project, Path, str]:
    project, repo = make_world(tmp_path, items={"a": ()}, config=config)
    (repo / "test_preexisting.py").write_text(
        "def test_broken():\n    assert False\n", encoding="utf-8"
    )
    git(repo, "add", "test_preexisting.py")
    git(repo, "commit", "-qm", "preexisting failure")
    return project, repo, git(repo, "rev-parse", "HEAD")


def _assert_stopped(blocker: str | None, merge_base: str) -> None:
    assert blocker is not None
    assert "outside-the-diff" in blocker
    assert "preexisting" in blocker
    assert NODE in blocker
    assert merge_base in blocker


def test_an_outside_the_diff_task_close_stops_without_a_fix_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_uv(tmp_path, monkeypatch)
    project, repo, merge_base = _world(tmp_path, TASK_CHECKS)
    runner = FakeRunner()

    blocker = build(start_run(project, repo, runner))

    _assert_stopped(blocker, merge_base)
    assert runner.roles() == ["build"]
    assert project.resolve("score:work-item", "a")["lifecycle_state"] == "in_progress"


def test_an_outside_the_diff_task_close_stops_even_with_a_code_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_uv(tmp_path, monkeypatch)
    project, repo, merge_base = _world(tmp_path, MIXED_TASK_CHECKS)

    def behave(call: Call) -> None:
        write_tasks(call)
        (call.cwd / "BROKEN").write_text("x\n")

    runner = FakeRunner(behave)

    blocker = build(start_run(project, repo, runner))

    _assert_stopped(blocker, merge_base)
    assert runner.roles() == ["build"]


def test_an_outside_the_diff_phase_verify_stops_without_a_repair_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_uv(tmp_path, monkeypatch)
    project, repo, _merge_base = _world(tmp_path, PHASE_CHECKS)
    runner = FakeRunner()
    run = start_run(project, repo, runner)
    assert build(run) is None
    head = Git(run.ready.place.worktree).head()
    merge_base = Git(run.ready.place.worktree).merge_base(run.ready.place.base, head)

    blocker = verify(run)

    _assert_stopped(blocker, merge_base)
    assert "repair" not in runner.roles()
    assert phase_repair_passes(project.records(), "ph") == []


def test_an_outside_the_diff_phase_verify_stops_even_with_a_code_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_uv(tmp_path, monkeypatch)
    project, repo, _merge_base = _world(tmp_path, MIXED_PHASE_CHECKS)

    def behave(call: Call) -> None:
        write_tasks(call)
        if call.role == "build":
            (call.cwd / "BROKEN").write_text("x\n")

    runner = FakeRunner(behave)
    run = start_run(project, repo, runner)
    assert build(run) is None
    head = Git(run.ready.place.worktree).head()
    merge_base = Git(run.ready.place.worktree).merge_base(run.ready.place.base, head)

    blocker = verify(run)

    _assert_stopped(blocker, merge_base)
    assert "repair" not in runner.roles()
    assert phase_repair_passes(project.records(), "ph") == []
