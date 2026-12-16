from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from deliver_run_support import Call, FakeRunner, failed, start_run, write_tasks
from deliver_support import add_blueprint, add_item, git, make_world

from orchestra.canon.project import Project
from orchestra.conductor.agents import AgentResult
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.context import JobFailed
from orchestra.stage.deliver.guard import UnsafeJob

_SANDBOX_OFF = '[deliver]\nsandbox = "off"\n'


def _world(tmp_path: Path, config: str = _SANDBOX_OFF) -> tuple[Project, Path]:
    project, repo = make_world(tmp_path, items={}, blueprint=False, config=config)
    add_item(project, "a", executor="subagent")
    add_item(project, "b", executor="subagent")
    add_blueprint(project)
    return project, repo


def _task_tree(repo: Path, task: str) -> Path:
    return repo / ".worktrees" / f"ph--{task}"


def _only(task: str, act: Callable[[Call], str | AgentResult | None]) -> FakeRunner:
    def behave(call: Call) -> str | AgentResult | None:
        if task in call.tasks:
            return act(call)
        return write_tasks(call)

    return FakeRunner(behave)


def test_parallel_jobs_work_in_private_copies_and_their_work_lands(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    seen: list[str] = []

    def behave(call: Call) -> None:
        seen.append(git(call.cwd, "worktree", "list", "--porcelain"))
        assert not call.cwd.is_relative_to(repo)
        assert call.cwd.name == repo.name
        assert git(call.cwd, "remote") == ""
        assert str(_task_tree(repo, next(iter(call.tasks)))) not in call.prompt
        write_tasks(call)
        (call.cwd / "base.txt").unlink()

    runner = FakeRunner(behave)

    run = start_run(project, repo, runner)

    assert build(run) is None

    assert [str(repo) in listing for listing in seen] == [False, False]
    tree = run.ready.place.worktree
    assert (tree / "a.txt").read_text() == "a\n"
    assert (tree / "b.txt").read_text() == "b\n"
    assert not (tree / "base.txt").exists()
    assert not any(call.cwd.exists() for call in runner.calls)


def test_a_job_that_writes_into_the_worktree_of_a_parallel_job_stops_the_run(
    tmp_path: Path,
) -> None:
    project, repo = _world(tmp_path)

    def stray(call: Call) -> None:
        write_tasks(call)
        (_task_tree(repo, "b") / "stray.txt").write_text("from a\n")

    runner = _only("a", stray)
    run = start_run(project, repo, runner)

    with pytest.raises(UnsafeJob) as stopped:
        build(run)

    message = str(stopped.value)
    assert f"in {_task_tree(repo, 'b')}: changed stray.txt" in message
    assert run.project.list("conductor:execution-report") == []
    assert not (_task_tree(repo, "b") / "b.txt").exists()
    kept = [call.cwd for call in runner.calls]
    assert all(str(path) in message and path.is_dir() for path in kept)


def test_a_failed_parallel_job_keeps_its_partial_work_for_the_next_run(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)

    def stop_halfway(call: Call) -> AgentResult:
        (call.cwd / "half.txt").write_text("half\n")
        return failed("timed out")

    with pytest.raises(JobFailed):
        build(start_run(project, repo, _only("a", stop_halfway)))

    assert (_task_tree(repo, "a") / "half.txt").read_text() == "half\n"

    found: list[str] = []

    def finish(call: Call) -> None:
        found.append((call.cwd / "half.txt").read_text())
        write_tasks(call)

    assert build(start_run(project, repo, FakeRunner(finish))) is None
    assert found == ["half\n"]


def test_parallel_sandboxed_jobs_run_directly_in_their_real_worktrees(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, config="")

    def behave(call: Call) -> None:
        assert call.sandbox is True
        task = next(iter(call.tasks))
        assert call.cwd == _task_tree(repo, task)
        write_tasks(call)

    runner = FakeRunner(behave)
    run = start_run(project, repo, runner)

    assert build(run) is None

    tree = run.ready.place.worktree
    assert (tree / "a.txt").read_text() == "a\n"
    assert (tree / "b.txt").read_text() == "b\n"
