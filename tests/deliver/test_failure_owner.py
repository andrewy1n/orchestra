from __future__ import annotations

import os
import shlex
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest
from deliver_run_support import REVIEW_PASS, Call, FakeRunner, failed, start_run, write_tasks
from deliver_support import git, make_world

from orchestra.canon.project import Project
from orchestra.conductor.agents import AgentResult
from orchestra.conductor.agents.telemetry import read_events
from orchestra.conductor.verification.repair_pass import phase_repair_passes
from orchestra.stage.deliver import prompts
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.evidence import blocker_in
from orchestra.stage.deliver.verify_loop import verify
from orchestra.tools.git import Git

NODE = "test_preexisting.py::test_broken"
TASK_CHECKS = f"""
[checks.preexisting]
kind = "static"
command = '''printf 'FAILED {NODE} - assert False\\n'; exit 1'''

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
command = '''printf 'FAILED {NODE} - assert False\\n'; exit 1'''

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
command = '''printf 'FAILED {NODE} - assert False\\n'; head -c 5000 /dev/zero | tr "\\000" x; exit 1'''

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
command = '''printf 'FAILED {NODE} - assert False\\n'; exit 1'''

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


@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        (
            "BLOCKED a: contract-gate: gate evidence is impossible",
            "contract-gate: gate evidence is impossible",
        ),
        (
            "BLOCKED a: contract-repo: repository rule conflicts",
            "contract-repo: repository rule conflicts",
        ),
        ("BLOCKED a: environment: missing tool", "environment: missing tool"),
        ("BLOCKED a: missing tool", "unspecified: missing tool"),
        ("BLOCKED a: unknown: missing tool", "unspecified: unknown: missing tool"),
    ],
)
def test_job_blocker_names_its_kind(reply: str, expected: str) -> None:
    blocker = blocker_in(reply, "a")
    assert blocker is not None
    assert (blocker.kind, blocker.reason) == tuple(expected.split(": ", 1))


def test_build_fix_and_repair_prompts_list_the_blocker_kinds(tmp_path: Path) -> None:
    task = prompts.TaskPrompt("a", "Build a.", tmp_path)
    job_prompts = (
        prompts.build_prompt(task),
        prompts.batch_prompt((task,)),
        prompts.fix_prompt(task, ("refused",)),
        prompts.repair_prompt("lane-1", "Repair lane.", tmp_path),
    )
    for prompt in job_prompts:
        assert ": <kind>: <reason>" in prompt
        for kind in ("contract-gate", "contract-repo", "environment"):
            assert f"`{kind}`" in prompt


def test_a_typed_build_blocker_records_its_owner_and_kind_on_resume(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, items={"a": ()})
    runner = FakeRunner(lambda call: "BLOCKED a: environment: missing tool")

    expected = "task a: environment: missing tool"
    assert build(start_run(project, repo, runner)) == expected
    assert build(start_run(project, repo, FakeRunner())) == expected

    blocked = [event for event in read_events(repo, "ph") if event.kind == "BLOCKED"]
    assert [(event.owner, event.fields["reason"], event.excerpt) for event in blocked] == [
        ("environment", "environment", expected)
    ] * 2


def test_build_blocker_priority_is_preserved_on_resume(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, items={"a": (), "b": (), "c": (), "d": ()})
    runner = FakeRunner(
        lambda call: "\n".join(
            [
                "BLOCKED a: legacy blocker",
                "BLOCKED b: contract-gate: missing check",
                "BLOCKED c: contract-repo: incompatible scope",
                "BLOCKED d: environment: missing tool",
            ]
        )
    )

    assert build(start_run(project, repo, runner))
    assert build(start_run(project, repo, FakeRunner()))

    blocked = [event for event in read_events(repo, "ph") if event.kind == "BLOCKED"]
    assert [(event.owner, event.fields["reason"]) for event in blocked] == [
        ("environment", "environment"),
        ("environment", "environment"),
    ]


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


def _world(
    tmp_path: Path, config: str, *, items: Mapping[str, Sequence[str]] | None = None
) -> tuple[Project, Path, str]:
    project, repo = make_world(tmp_path, items=items, config=config)
    (repo / "test_preexisting.py").write_text(
        "def test_broken():\n    assert False\n", encoding="utf-8"
    )
    git(repo, "add", "test_preexisting.py")
    git(repo, "commit", "-qm", "preexisting failure")
    return project, repo, git(repo, "rev-parse", "HEAD")


def _write_or_pass(call: Call) -> str | None:
    if call.role == "review":
        return REVIEW_PASS
    write_tasks(call)
    return None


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
    assert [
        (event.owner, event.fields["reason"])
        for event in read_events(repo, "ph")
        if event.kind == "BLOCKED"
    ] == [("environment", "base-failure")]
    assert any(
        record["payload"].get("check") == "preexisting"
        and record["payload"].get("owner") == "outside-the-diff"
        for record in project.list("tuner:check-run")
    )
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
    assert [
        (event.owner, event.fields["reason"])
        for event in read_events(repo, "ph")
        if event.kind == "BLOCKED"
    ] == [("environment", "base-failure")]
    assert runner.roles() == ["build"]


def test_an_outside_the_diff_phase_verify_stops_without_a_repair_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_uv(tmp_path, monkeypatch)
    project, repo, _merge_base = _world(tmp_path, PHASE_CHECKS)
    runner = FakeRunner(_write_or_pass)
    run = start_run(project, repo, runner)
    assert build(run) is None
    head = Git(run.ready.place.worktree).head()
    merge_base = Git(run.ready.place.worktree).merge_base(run.ready.place.base, head)

    blocker = verify(run)

    _assert_stopped(blocker, merge_base)
    assert [
        (event.owner, event.fields["reason"])
        for event in read_events(repo, "ph")
        if event.kind == "BLOCKED"
    ] == [("environment", "base-failure")]
    assert any(
        record["payload"].get("check") == "preexisting"
        and record["payload"].get("owner") == "outside-the-diff"
        for record in project.list("tuner:check-run")
    )
    assert "repair" not in runner.roles()
    assert phase_repair_passes(project.records(), "ph") == []

    git(repo, "update-ref", "refs/heads/main", head)
    assert verify(run) == blocker


def test_an_outside_the_diff_phase_verify_stops_even_with_a_code_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_uv(tmp_path, monkeypatch)
    project, repo, _merge_base = _world(tmp_path, MIXED_PHASE_CHECKS)

    def behave(call: Call) -> str | None:
        if call.role == "build":
            (call.cwd / "BROKEN").write_text("x\n")
        return _write_or_pass(call)

    runner = FakeRunner(behave)
    run = start_run(project, repo, runner)
    assert build(run) is None
    head = Git(run.ready.place.worktree).head()
    merge_base = Git(run.ready.place.worktree).merge_base(run.ready.place.base, head)

    blocker = verify(run)

    _assert_stopped(blocker, merge_base)
    assert [
        (event.owner, event.fields["reason"])
        for event in read_events(repo, "ph")
        if event.kind == "BLOCKED"
    ] == [("environment", "base-failure")]
    assert "repair" not in runner.roles()
    assert phase_repair_passes(project.records(), "ph") == []


def test_a_base_failure_stop_is_recorded_when_a_later_merge_resolve_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_uv(tmp_path, monkeypatch)
    config = TASK_CHECKS.replace("printf", "test ! -f close-fail.txt || { printf", 1).replace(
        "exit 1'''", "exit 1; }'''", 1
    )
    project, repo, merge_base = _world(tmp_path, config, items={"a": (), "b": (), "c": ()})

    def behave(call: Call) -> AgentResult | None:
        if call.role == "resolve":
            return failed("resolver crashed")
        for task, root in call.tasks.items():
            if task in {"a", "b"}:
                (root / "base.txt").write_text(f"{task}\n", encoding="utf-8")
            if task == "c":
                (root / "close-fail.txt").write_text("x\n", encoding="utf-8")
        return None

    runner = FakeRunner(behave)

    blocker = build(start_run(project, repo, runner))

    _assert_stopped(blocker, merge_base)
    assert [
        (event.owner, event.fields["reason"])
        for event in read_events(repo, "ph")
        if event.kind == "BLOCKED"
    ] == [("environment", "base-failure")]
    assert "resolve" not in runner.roles()
    assert project.resolve("score:work-item", "a")["lifecycle_state"] == "done"
    assert project.resolve("score:work-item", "b")["lifecycle_state"] == "done"
    assert project.resolve("score:work-item", "c")["lifecycle_state"] == "in_progress"


def test_an_outside_the_diff_trial_merge_reports_the_attributed_owner(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _stub_uv(tmp_path, monkeypatch)
    config = TASK_CHECKS.replace("printf", "grep -qx merged base.txt || exit 0; printf", 1)
    project, repo, _ = _world(tmp_path, config, items={"a": (), "b": ()})

    def behave(call: Call) -> None:
        if call.role == "resolve":
            (call.cwd / "base.txt").write_text("merged\n", encoding="utf-8")
        else:
            for task, root in call.tasks.items():
                (root / "base.txt").write_text(f"{task}\n", encoding="utf-8")

    runner = FakeRunner(behave)
    run = start_run(project, repo, runner)

    blocker = build(run)

    tree = run.ready.place.worktree
    _assert_stopped(blocker, Git(tree).head())
    assert [
        (event.owner, event.fields["reason"])
        for event in read_events(repo, "ph")
        if event.kind == "BLOCKED"
    ] == [("environment", "base-failure")]
    assert runner.roles() == ["batch", "resolve"]
    assert Git(tree).resolve("MERGE_HEAD") is None


def test_code_refusal_containing_the_owner_label_still_gets_a_fix(tmp_path: Path) -> None:
    config = """
[checks.outside-the-diff]
kind = "static"
command = "test ! -f BROKEN"

[levels.task]
trigger = "task-close"
budget = 60
checks = ["outside-the-diff"]
"""
    project, repo, _ = _world(tmp_path, config)

    def behave(call: Call) -> None:
        if call.role == "fix":
            (call.cwd / "BROKEN").unlink()
        else:
            write_tasks(call)
            (call.cwd / "BROKEN").touch()

    runner = FakeRunner(behave)

    assert build(start_run(project, repo, runner)) is None
    assert runner.roles() == ["build", "fix"]
    assert [event.owner for event in read_events(repo, "ph") if event.kind == "REFUSED"] == ["code"]
