from __future__ import annotations

import io
import json
from dataclasses import replace
from pathlib import Path

import pytest
from deliver_run_support import (
    CLEAN_CHECK,
    Call,
    FakeRunner,
    failed,
    start_run,
    succeeded,
    write_tasks,
)
from deliver_support import add_blueprint, add_item, git, make_world

from orchestra.canon.project import Project
from orchestra.conductor.agents import AgentJob, AgentResult
from orchestra.conductor.agents.telemetry import read_events
from orchestra.conductor.verification.levels import budget
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.context import JobFailed, commit_tree


def _states(project: Project) -> dict[str, str]:
    return {
        record["subject"]: record["lifecycle_state"] for record in project.list("score:work-item")
    }


def _reports(project: Project) -> list[str]:
    return sorted(record["subject"] for record in project.list("conductor:execution-report"))


def _world(
    tmp_path: Path, items: dict[str, str], config: str = CLEAN_CHECK
) -> tuple[Project, Path]:
    """`items` maps each work item to its executor."""
    project, repo = make_world(tmp_path, items={}, blueprint=False, config=config)
    for slug, executor in items.items():
        add_item(project, slug, executor=executor)
    add_blueprint(project)
    return project, repo


def test_each_subagent_task_gets_a_build_job_and_its_own_landing(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "subagent", "b": "subagent"})
    runner = FakeRunner()
    run = start_run(project, repo, runner)

    assert build(run) is None

    assert runner.roles() == ["build", "build"]
    assert [list(call.tasks.values()) for call in runner.calls] == [
        [call.cwd] for call in runner.calls
    ]
    assert len({call.cwd for call in runner.calls}) == 2
    assert _states(project) == {"a": "done", "b": "done"}
    assert _reports(project) == ["a", "b"]
    tree = run.ready.place.worktree
    assert (tree / "a.txt").exists() and (tree / "b.txt").exists()


@pytest.mark.parametrize(("executor", "role"), [("subagent", "build"), ("inline", "batch")])
def test_a_build_job_gets_the_builder_check_commands_of_the_repo(
    tmp_path: Path, executor: str, role: str
) -> None:
    config = (
        '[deliver]\nbuilder_checks = ["guards"]\n\n'
        '[checks.guards]\nkind = "static"\ncommand = "run-the-guards"\n'
    )
    project, repo = _world(tmp_path, {"a": executor, "b": executor}, config=config)
    runner = FakeRunner()

    assert build(start_run(project, repo, runner)) is None

    assert set(runner.roles()) == {role}
    assert all("  - `run-the-guards`" in call.prompt for call in runner.calls)


@pytest.mark.parametrize(("executor", "role"), [("subagent", "build"), ("inline", "batch")])
def test_only_build_batch_and_fix_jobs_get_the_builder_paths_as_their_pytest_limit(
    tmp_path: Path, executor: str, role: str
) -> None:
    config = (
        '[deliver]\nbuilder_checks = ["guards"]\n\n'
        '[checks.guards]\nkind = "static"\ncommand = "pytest -n auto orchestra.toml"\n\n'
        + CLEAN_CHECK
    )
    project, repo = _world(tmp_path, {"a": executor, "b": executor}, config=config)
    limits: list[tuple[str, str | None]] = []

    class Recording(FakeRunner):
        def run(self, job: AgentJob) -> AgentResult:
            limits.append((job.role, job.extra_env.get(budget.JOB_PYTEST_PATHS)))
            return super().run(job)

    def behave(call: Call) -> None:
        write_tasks(call)
        broken = call.cwd / "BROKEN"
        if call.role == "fix":
            broken.unlink()
        elif call.role in ("build", "batch"):
            broken.write_text("x\n")

    run = start_run(project, repo, Recording(behave))
    assert build(run) is None
    tree = run.ready.place.worktree
    run.job("repair", "lane", "p", tree, route=run.role_route("repair"))

    assert {name for name, _ in limits} == {role, "fix", "repair"}
    allowed = '[["orchestra.toml"]]'
    assert [limit for name, limit in limits] == [
        None if name == "repair" else allowed for name, _ in limits
    ]


def test_the_inline_tasks_of_a_wave_share_one_batch_job(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "inline", "b": "inline"})
    runner = FakeRunner()

    assert build(start_run(project, repo, runner)) is None

    (call,) = runner.calls
    assert call.role == "batch"
    assert call.cwd == repo / ".worktrees" / "ph--a"
    assert call.extra_dirs == (repo / ".worktrees" / "ph--b",)
    assert _reports(project) == ["a", "b"]
    bodies = [record.get("body") or "" for record in project.list("conductor:execution-report")]
    assert all("tokens_total: 5" in body for body in bodies)


def test_a_later_wave_builds_on_the_merged_earlier_wave(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, items={"a": (), "b": ("a",)})
    seen: list[bool] = []

    def behave(call: Call) -> None:
        if "b" in call.tasks:
            seen.append((call.cwd / "a.txt").exists())
        write_tasks(call)

    assert build(start_run(project, repo, FakeRunner(behave))) is None

    assert seen == [True]


def test_a_refused_task_gets_a_fix_job_with_the_reasons(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "inline"})

    def behave(call: Call) -> None:
        write_tasks(call)
        broken = call.cwd / "BROKEN"
        if call.role == "build":
            broken.write_text("x\n")
        else:
            broken.unlink()

    runner = FakeRunner(behave)

    assert build(start_run(project, repo, runner)) is None

    assert runner.roles() == ["build", "fix"]
    assert "task check clean: fail" in runner.calls[1].prompt
    assert _states(project) == {"a": "done"}


def test_a_task_that_stays_refused_blocks_after_the_fix_retries(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "inline"})

    def behave(call: Call) -> None:
        (call.cwd / "BROKEN").write_text(f"{len(runner.calls)}\n")

    runner = FakeRunner(behave)

    blocker = build(start_run(project, repo, runner))

    assert blocker is not None
    assert blocker.startswith("task a: ")
    assert "task check clean: fail" in blocker
    (event,) = [event for event in read_events(repo, "ph") if event.kind == "BLOCKED"]
    assert (event.owner, event.fields["reason"]) == ("contract", "task-refused")
    assert runner.roles() == ["build", "fix", "fix"]
    assert _states(project) == {"a": "in_progress"}


def test_a_blocked_job_stops_without_a_fix_job_and_keeps_the_other_tasks(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "subagent", "b": "subagent"})

    def behave(call: Call) -> str | None:
        write_tasks(call)
        return "BLOCKED a: the contract contradicts itself" if "a" in call.tasks else None

    runner = FakeRunner(behave)
    run = start_run(project, repo, runner)

    assert build(run) == "task a: unspecified: the contract contradicts itself"

    assert runner.roles() == ["build", "build"]
    assert _states(project) == {"a": "in_progress", "b": "done"}
    assert (run.ready.place.worktree / "b.txt").exists()


def test_a_failed_job_raises_and_a_second_run_finishes_the_task_once(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "subagent", "b": "subagent"})

    def behave(call: Call) -> AgentResult | None:
        if "b" in call.tasks:
            return failed("slow down", "rate_limit")
        write_tasks(call)
        return None

    with pytest.raises(JobFailed, match="b: error kind rate_limit: slow down"):
        build(start_run(project, repo, FakeRunner(behave)))
    assert _states(project) == {"a": "done", "b": "in_progress"}

    runner = FakeRunner()
    assert build(start_run(project, repo, runner)) is None

    assert [list(call.tasks) for call in runner.calls] == [["b"]]
    assert _reports(project) == ["a", "b"]


def test_a_job_that_raises_still_lets_the_other_tasks_land(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "subagent", "b": "subagent"})

    def behave(call: Call) -> None:
        if "a" in call.tasks:
            raise JobFailed("claude timed out")
        write_tasks(call)

    with pytest.raises(JobFailed, match="timed out"):
        build(start_run(project, repo, FakeRunner(behave)))

    assert _states(project) == {"a": "in_progress", "b": "done"}


def test_a_commit_that_a_hook_refuses_goes_to_a_fix_job(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "inline"})
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text("#!/bin/sh\ntest ! -e BROKEN || { echo no BROKEN files; exit 1; }\n")
    hook.chmod(0o755)

    def behave(call: Call) -> None:
        write_tasks(call)
        if call.role == "build":
            (call.cwd / "BROKEN").write_text("x\n")
        else:
            (call.cwd / "BROKEN").unlink()

    runner = FakeRunner(behave)

    assert build(start_run(project, repo, runner)) is None

    assert runner.roles() == ["build", "fix"]
    assert "no BROKEN files" in runner.calls[1].prompt


def test_a_blocked_task_stays_blocked_until_a_newer_blueprint(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "inline"})
    first = FakeRunner(lambda call: "BLOCKED a: R1 cannot hold")
    assert build(start_run(project, repo, first)) == "task a: unspecified: R1 cannot hold"
    second = FakeRunner()

    assert build(start_run(project, repo, second)) == "task a: unspecified: R1 cannot hold"
    assert second.calls == []
    blocked = [event for event in read_events(repo, "ph") if event.kind == "BLOCKED"]
    assert [event.excerpt for event in blocked] == ["task a: unspecified: R1 cannot hold"] * 2

    planned = project.resolve("score:blueprint", "ph")
    project.supersede(
        planned["id"],
        record_type="score:blueprint",
        body=(planned.get("body") or "").replace("- base.txt", "- a.txt"),
    )
    assert build(start_run(project, repo, second)) is None
    assert second.roles() == ["build"]


def test_a_staged_store_file_goes_to_a_fix_job_and_never_enters_a_commit(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "inline"})

    def behave(call: Call) -> None:
        if call.role == "fix":
            git(call.cwd, "restore", "--staged", ".canon/stray.json")
            return
        write_tasks(call)
        (call.cwd / ".canon" / "stray.json").write_text("{}\n")
        git(call.cwd, "add", "-f", ".canon/stray.json")

    runner = FakeRunner(behave)

    assert build(start_run(project, repo, runner)) is None

    assert runner.roles() == ["build", "fix"]
    assert ".canon/stray.json" in runner.calls[1].prompt
    assert "stray.json" not in git(repo, "log", "--name-only", "phase/ph")


def test_a_task_commit_takes_a_changed_schema_snapshot(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "inline"})

    def behave(call: Call) -> None:
        write_tasks(call)
        (call.cwd / ".canon" / "schemas" / "new.json").write_text("{}\n")

    run = start_run(project, repo, FakeRunner(behave))

    assert build(run) is None

    assert (run.ready.place.worktree / ".canon" / "schemas" / "new.json").exists()
    assert git(run.ready.place.worktree, "status", "--porcelain", "--", ".canon/schemas") == ""


def test_a_failed_git_add_is_returned_as_the_commit_refusal(tmp_path: Path) -> None:
    _, repo = _world(tmp_path, {"a": "inline"})
    (repo / "new.txt").write_text("new\n")
    (repo / ".git" / "index.lock").write_text("")

    assert commit_tree(repo, "feat: new").startswith("git add failed: ")


def test_a_batch_blocker_that_names_no_task_stops_the_run(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "inline", "b": "inline"})

    with pytest.raises(JobFailed, match="names no task"):
        build(start_run(project, repo, FakeRunner(lambda call: "BLOCKED: cannot")))

    assert _states(project) == {"a": "in_progress", "b": "in_progress"}
    assert _reports(project) == []


def test_a_batch_blocker_holds_only_the_task_it_names(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "inline", "b": "inline"})

    def behave(call: Call) -> str:
        write_tasks(call)
        return "BLOCKED a: cannot"

    assert build(start_run(project, repo, FakeRunner(behave))) == "task a: unspecified: cannot"

    assert _states(project) == {"a": "in_progress", "b": "done"}


def _conflicting(call: Call) -> None:
    if call.role == "resolve":
        (call.cwd / "base.txt").write_text("a and b\n")
        return
    for task, root in call.tasks.items():
        (root / "base.txt").write_text(f"{task}\n")


def _used(call: Call) -> AgentResult:
    write_tasks(call)
    return replace(succeeded("done", tokens=11), model="m1", cost_usd=0.5, duration_s=8.0)


def test_a_batch_job_splits_its_usage_over_the_reports(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "inline", "b": "inline"})

    assert build(start_run(project, repo, FakeRunner(_used))) is None

    usage = {
        record["subject"]: [
            record["payload"].get(name)
            for name in ("runner", "model", "tokens_total", "cost_usd", "job_duration_s", "attempt")
        ]
        for record in project.list("conductor:execution-report")
    }
    assert usage == {
        "a": ["claude-cli", "m1", 6, 0.25, 4.0, 1],
        "b": ["claude-cli", "m1", 5, 0.25, 4.0, 1],
    }


def test_jobs_jsonl_has_one_line_per_job_with_the_whole_usage(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "inline", "b": "inline"})

    def behave(call: Call) -> AgentResult:
        result = _used(call)
        broken = call.cwd / "BROKEN"
        if call.role == "batch":
            broken.write_text("x\n")
        else:
            broken.unlink()
        return result

    run = start_run(project, repo, FakeRunner(behave))

    assert build(run) is None

    text = (run.progress.directory / "jobs.jsonl").read_text()
    lines = [json.loads(line) for line in text.splitlines()]
    assert [line["event"] for line in lines] == ["start", "end", "start", "end"]
    batch, fix = [line for line in lines if line["event"] == "end"]
    assert {
        key: batch[key]
        for key in (
            "role",
            "name",
            "status",
            "error_kind",
            "runner",
            "model",
            "tokens_total",
            "cost_usd",
            "duration_s",
            "pool",
            "policy",
            "dropped",
            "tier_moves",
        )
    } == {
        "role": "batch",
        "name": "a+1",
        "status": "ok",
        "error_kind": "none",
        "runner": "claude-cli",
        "model": "m1",
        "tokens_total": 11,
        "cost_usd": 0.5,
        "duration_s": 8.0,
        "pool": ["claude-cli"],
        "policy": "preference",
        "dropped": [],
        "tier_moves": [],
    }
    assert lines[0]["job_id"] == batch["job_id"]
    assert lines[0]["prompt_file"] == batch["prompt_file"]
    assert "/" not in str(batch["prompt_file"]) and str(batch["prompt_file"]).endswith(".md")
    assert "/" not in str(batch["transcript_file"]) and str(batch["transcript_file"]).endswith(
        ".transcript"
    )
    assert (fix["role"], fix["name"]) == ("fix", "a")
    attempts = sorted(
        (record["subject"], record["payload"]["attempt"])
        for record in project.list("conductor:execution-report")
    )
    assert attempts == [("a", 1), ("a", 2), ("b", 1)]


def test_a_failed_job_still_gets_a_jobs_jsonl_line(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "inline"})
    run = start_run(project, repo, FakeRunner(lambda call: failed("slow down", "rate_limit")))

    with pytest.raises(JobFailed):
        build(run)

    lines = [
        json.loads(line)
        for line in (run.progress.directory / "jobs.jsonl").read_text().splitlines()
    ]
    assert [line["event"] for line in lines] == ["start", "end"]
    assert (lines[1]["status"], lines[1]["error_kind"]) == ("error", "rate_limit")
    assert "/" not in str(lines[1]["transcript_file"])


def test_a_merge_conflict_gets_a_resolve_job(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "subagent", "b": "subagent"})
    runner = FakeRunner(_conflicting)
    run = start_run(project, repo, runner)

    assert build(run) is None

    resolve = runner.calls[-1]
    assert (resolve.role, resolve.cwd) == ("resolve", run.ready.place.worktree)
    assert "`base.txt`" in resolve.prompt
    assert "# Brief: a" in resolve.prompt and "# Brief: b" in resolve.prompt
    assert (run.ready.place.worktree / "base.txt").read_text() == "a and b\n"
    assert git(run.ready.place.worktree, "status", "--porcelain") == ""


def test_a_refused_resolve_blocks_and_leaves_no_merge_behind(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "subagent", "b": "subagent"})

    def behave(call: Call) -> None:
        if call.role != "resolve":
            _conflicting(call)

    run = start_run(project, repo, FakeRunner(behave))

    blocker = build(run)

    assert blocker is not None
    assert "conflict marker remains in: base.txt" in blocker
    (event,) = [event for event in read_events(repo, "ph") if event.kind == "BLOCKED"]
    assert (event.owner, event.fields["reason"]) == ("contract", "merge-refused")
    assert git(run.ready.place.worktree, "status", "--porcelain") == ""


def test_a_merge_resolve_job_keeps_its_blocker_kind(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "subagent", "b": "subagent"})

    def behave(call: Call) -> str | None:
        if call.role == "resolve":
            return "BLOCKED b: environment: missing tool"
        _conflicting(call)
        return None

    run = start_run(project, repo, FakeRunner(behave))
    assert build(run) == "merge of b: environment: missing tool"
    (event,) = [event for event in read_events(repo, "ph") if event.kind == "BLOCKED"]
    assert (event.owner, event.fields["reason"]) == ("environment", "environment")
    assert git(run.ready.place.worktree, "status", "--porcelain") == ""


def test_progress_goes_to_the_stream_and_the_log(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "inline"})
    stream = io.StringIO()
    run = start_run(project, repo, FakeRunner(), stream)

    build(run)

    lines = stream.getvalue().splitlines()
    assert "wave 1: started a" in lines
    assert "a: landed" in lines
    assert "wave: 1/1 tasks landed" in lines
    log = (run.progress.directory / "run.log").read_text()
    assert "a: landed" in log
    assert "done" in log
