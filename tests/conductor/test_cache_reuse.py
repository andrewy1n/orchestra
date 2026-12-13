from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort

from orchestra.canon.check_run import read_check_runs
from orchestra.canon.project import Project
from orchestra.canon.project_config import load_project_config
from orchestra.conductor.verification.levels import job, run_trigger
from orchestra.conductor.verification.levels.cache_lookup import phase_cache_lookup
from orchestra.conductor.verification.levels.collect import collect_run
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


def trigger(
    project: Project,
    runner: Counter,
    *,
    record: bool = True,
    changed_paths: tuple[str, ...] = ("src/a.py",),
) -> CheckOutcome:
    root = project.project_root
    lookup = phase_cache_lookup(lambda: project.list("tuner:check-run"), "p1", "phase-verify")
    run = run_trigger(
        root,
        "phase-verify",
        "HEAD",
        runner=runner,
        base="HEAD",
        changed_paths=changed_paths,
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


def test_a_run_without_a_revision_never_uses_the_cache(project: Project) -> None:
    runner = Counter()
    lookup = phase_cache_lookup(lambda: project.list("tuner:check-run"), "p1", "phase-verify")
    for _ in range(2):
        run_trigger(
            project.project_root,
            "phase-verify",
            "",
            runner=runner,
            base="HEAD",
            changed_paths=("src/a.py",),
            cache_lookup=lookup,
        )
    assert runner.runs == 2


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
    runs = read_check_runs(project.list("tuner:check-run"))
    (first,) = [run for run in runs if run.reused_from is None]
    (second,) = [run for run in runs if run.reused_from is not None]
    assert second.reused_from == first.id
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


def test_land_runs_with_a_passing_cache_entry(project: Project) -> None:
    root = project.project_root
    config = CONFIG % ""
    (root / "orchestra.toml").write_text(
        config + '\n[levels.land]\ntrigger = "land"\nbudget = 60\nchecks = ["slow"]\n',
        encoding="utf-8",
    )
    git(root, "commit", "-qam", "add land level")
    runner = Counter()
    trigger(project, runner)
    lookup = phase_cache_lookup(lambda: project.list("tuner:check-run"), "p1", "phase-verify")

    for base in (None, "HEAD"):
        runs = runner.runs
        (outcome,) = run_trigger(
            root, "land", "HEAD", runner=runner, base=base, cache_lookup=lookup
        ).outcomes

        assert runner.runs == runs + 1
        assert outcome.status == "pass"
        assert outcome.reused_from is None


def test_detached_worker_reuses_and_collector_records_result(
    project: Project, tmp_path: Path
) -> None:
    root = project.project_root
    (root / "orchestra.toml").write_text(
        (CONFIG % "").replace('command = "true"', 'command = "echo ran >> marker"'),
        encoding="utf-8",
    )
    git(root, "commit", "-qam", "add command marker")
    checkout = tmp_path / "checkout"
    git(root, "clone", "-q", str(root), str(checkout))

    for _ in range(2):
        run_id = job.start(checkout, "phase-verify", "HEAD", "HEAD", root, phase="p1")
        deadline = time.monotonic() + 5
        state = job.poll(checkout, run_id)
        while state["state"] == job.RUNNING and time.monotonic() < deadline:
            time.sleep(0.02)
            state = job.poll(checkout, run_id)
        assert state.get("reason") == "completed"
        collect_run(project, checkout, run_id, state, phase="p1", effort="alpha")

    runs = read_check_runs(project.list("tuner:check-run"))
    (first,) = [run for run in runs if run.reused_from is None]
    (reused,) = [run for run in runs if run.reused_from is not None]
    assert (checkout / "marker").read_text() == "ran\n"
    assert first.execution_digest
    assert first.scope_digest
    assert reused.execution_digest == first.execution_digest
    assert reused.scope_digest == first.scope_digest
    assert reused.result == "pass"
    assert reused.reused_from == first.id


def test_land_selects_the_full_test_suites() -> None:
    config = load_project_config(Path(__file__).resolve().parents[2])
    suites = {"test-canon", "test-tuner", "test-integration", "test-packaging"}
    assert config.levels["land"].trigger == "land"
    assert suites.issubset(config.levels["land"].checks)
    assert config.checks["test-canon"].inputs == (
        "orchestra/**",
        "dashboard/backend/**",
        "tests/**",
        "pyproject.toml",
        "uv.lock",
        "orchestra.toml",
    )
    assert config.checks["test-tuner"].inputs == config.checks["test-canon"].inputs
    assert config.checks["test-orchestra"].inputs == (
        "orchestra/**",
        "dashboard/**",
        "tests/**",
        "pyproject.toml",
        "uv.lock",
        "orchestra.toml",
    )


def test_scoped_cache_hit_requires_the_same_command_files(project: Project) -> None:
    root = project.project_root
    (root / "src" / "b.py").write_text("b = 1\n", encoding="utf-8")
    (root / "orchestra.toml").write_text(
        (CONFIG % 'scope = ["src/**"]').replace('command = "true"', 'command = "true {files}"'),
        encoding="utf-8",
    )
    git(root, "add", "-A")
    git(root, "commit", "-qm", "add scoped command")
    runner = Counter()
    trigger(project, runner)
    skipped = trigger(project, runner, record=False, changed_paths=("notes.md",))
    other = trigger(project, runner, changed_paths=("src/b.py",))
    reused = trigger(project, runner, changed_paths=("src/b.py",))

    assert skipped.status == "skip"
    assert other.reused_from is None
    assert reused.reused_from is not None
    assert runner.runs == 2
