from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort

from orchestra.canon.check_run import read_check_runs
from orchestra.canon.project import Project
from orchestra.canon.project_config import load_project_config
from orchestra.conductor.verification.levels import run_trigger
from orchestra.conductor.verification.levels.cache_lookup import phase_cache_lookup
from orchestra.conductor.verification.levels.records import write_check_run
from orchestra.conductor.verification.levels.runner import CheckOutcome
from orchestra.tuner.evidence.digests import reset_tool_versions

CONFIG = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

[checks.slow]
kind = "static"
command = "true"
cache = true
inputs = ["src/**"]
%s

[levels.lvl]
trigger = "phase-verify"
budget = 60
checks = ["slow"]
"""


class Done:
    returncode = 0


class Counter:
    def __init__(self) -> None:
        self.runs = 0

    def __call__(self, command: str, **_kwargs: object) -> Done:
        self.runs += 1
        return Done()


def git(root: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.email=t@example.com", "-c", "user.name=t", *args],
        cwd=root,
        check=True,
        capture_output=True,
    )


@pytest.fixture(autouse=True)
def fresh_versions() -> None:
    reset_tool_versions()


@pytest.fixture
def project(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "store")
    seed_effort(project)
    root = project.project_root
    (root / "src").mkdir()
    (root / "src" / "a.py").write_text("a = 1\n")
    (root / "notes.md").write_text("n\n")
    configure(root, "")
    return project


def configure(root: Path, extra: str) -> None:
    (root / "orchestra.toml").write_text(CONFIG % extra, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "change", "--allow-empty")


def trigger(project: Project, runner: Counter, *, record: bool = True) -> CheckOutcome:
    root = project.project_root
    lookup = phase_cache_lookup(lambda: project.list("tuner:check-run"), "p1", "phase-verify")
    run = run_trigger(
        root,
        "phase-verify",
        "HEAD",
        runner=runner,
        base="HEAD",
        changed_paths=["src/a.py"],
        cache_lookup=lookup,
    )
    (outcome,) = run.outcomes
    if record:
        write_check_run(
            project,
            phase="p1",
            effort="alpha",
            check=load_project_config(root).checks["slow"],
            trigger="phase-verify",
            levels=outcome.levels,
            revision="HEAD",
            result="pass",
            exit_code=outcome.exit_code,
            execution_digest=outcome.execution_digest,
            scope_digest=outcome.scope_digest,
            reused_from=outcome.reused_from,
        )
    return outcome


def test_unchanged_tree_runs_once_for_two_calls(project: Project) -> None:
    runner = Counter()
    trigger(project, runner)
    trigger(project, runner)
    assert runner.runs == 1


def test_in_scope_change_runs_again(project: Project) -> None:
    runner = Counter()
    trigger(project, runner)
    (project.project_root / "src" / "a.py").write_text("a = 2\n")
    git(project.project_root, "commit", "-qam", "edit")
    trigger(project, runner)
    assert runner.runs == 2


def test_file_outside_inputs_keeps_the_hit(project: Project) -> None:
    runner = Counter()
    trigger(project, runner)
    (project.project_root / "notes.md").write_text("changed\n")
    git(project.project_root, "commit", "-qam", "edit")
    trigger(project, runner)
    assert runner.runs == 1


def test_reused_check_run_carries_reused_from(project: Project) -> None:
    runner = Counter()
    trigger(project, runner)
    trigger(project, runner)
    first, second = read_check_runs(project.list("tuner:check-run"))
    assert (first.reused_from, second.reused_from) == (None, first.id)
    assert second.result == "pass"


def test_unreadable_tool_version_always_runs(project: Project) -> None:
    configure(project.project_root, 'tools = ["no-such-tool-for-orchestra"]')
    runner = Counter()
    trigger(project, runner)
    trigger(project, runner)
    assert runner.runs == 2


def test_check_without_cache_opt_in_always_runs(project: Project) -> None:
    root = project.project_root
    (root / "orchestra.toml").write_text(
        (CONFIG % "").replace("cache = true\n", ""), encoding="utf-8"
    )
    git(root, "commit", "-qam", "no cache")
    runner = Counter()
    trigger(project, runner)
    trigger(project, runner)
    assert runner.runs == 2
