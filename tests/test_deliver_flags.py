from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

import pytest
from deliver_run_support import CLEAN_CHECK, Call, FakeClock, FakeRunner, failed, start_run
from deliver_support import PHASE, add_blueprint, add_item, git, make_world

from orchestra import cli
from orchestra.canon.project import Project
from orchestra.conductor.agents import AgentResult
from orchestra.conductor.agents.ledger import Ledger, ledger_path
from orchestra.stage.deliver import routing
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.context import JobFailed
from orchestra.stage.deliver.preflight import Refused
from orchestra.stage.deliver.routing import NoRunner, RunnerFlags

_RUNNERS = ("one", "two", "three")
_AGENTS = (
    '\n[agents]\ntier_order = ["light", "heavy"]\nquota_wait_max_s = 0\n'
    + "".join(
        f'[agents.runners.{name}]\nadapter = "claude-cli"\nmodel = "{name}"\n'
        + ('tags = ["gpu"]\n' if name == "two" else "")
        for name in _RUNNERS
    )
    + f"[agents.tiers.light]\npool = {json.dumps(['one', 'two'])}\n"
    + 'policy = "preference"\n'
    + '[agents.tiers.heavy]\npool = ["three"]\npolicy = "preference"\n'
    + '[agents.sizes]\nXS = "light"\nS = "light"\nM = "light"\nL = "heavy"\nXL = "heavy"\n'
    + '[agents.roles]\nrepair = "light"\nreview = "heavy"\n'
)


def _world(
    tmp_path: Path, routing: Mapping[str, str | list[str]] | None = None
) -> tuple[Project, Path]:
    project, repo = make_world(tmp_path, items={}, blueprint=False, config=CLEAN_CHECK + _AGENTS)
    add_item(project, "a", executor="subagent", routing=routing)
    add_blueprint(project)
    return project, repo


def _models(runner: FakeRunner) -> list[str | None]:
    return [call.model for call in runner.calls]


@pytest.mark.parametrize(
    ("flags", "model"),
    [
        (RunnerFlags(prefer=("two",)), "two"),
        (RunnerFlags(prefer=("three", "two", "one")), "two"),
        (RunnerFlags(exclude=("one",)), "two"),
        (RunnerFlags(exclude=("one", "two")), "three"),
        (RunnerFlags(runner="three"), "three"),
    ],
)
def test_each_flag_changes_the_pick(tmp_path: Path, flags: RunnerFlags, model: str) -> None:
    project, repo = _world(tmp_path)
    runner = FakeRunner()

    assert build(start_run(project, repo, runner, flags=flags)) is None

    assert _models(runner) == [model]


def test_a_forced_runner_that_faults_is_not_replaced(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    runner = FakeRunner(lambda call: failed("fault"))

    with pytest.raises(JobFailed):
        build(start_run(project, repo, runner, flags=RunnerFlags(runner="one")))

    assert _models(runner) == ["one"]


def test_a_paused_forced_runner_stops_the_run(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)
    clock = FakeClock()
    ledger = Ledger(ledger_path(repo), clock.time)
    for _ in range(3):
        ledger.end(ledger.start("one", ("one",)), "one", "crash")
    flags = RunnerFlags(runner="one")

    with pytest.raises(NoRunner, match="one: paused"):
        build(start_run(project, repo, FakeRunner(), clock=clock, flags=flags))


def test_a_refused_landing_does_not_move_a_forced_runner_up(tmp_path: Path) -> None:
    project, repo = _world(tmp_path)

    def stays_broken(call: Call) -> AgentResult | None:
        with (call.cwd / "BROKEN").open("a") as broken:
            broken.write("x\n")
        return None

    runner = FakeRunner(stays_broken)

    assert build(start_run(project, repo, runner, flags=RunnerFlags(runner="one"))) is not None

    assert _models(runner) == ["one", "one", "one"]


@pytest.mark.parametrize(
    ("argv", "model"),
    [
        (["--prefer", "two"], "two"),
        (["--exclude", "one"], "two"),
        (["--exclude", "one", "--exclude", "two"], "three"),
        (["--runner", "three"], "three"),
    ],
)
def test_a_flag_on_the_command_line_picks_the_runner_of_the_job(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, argv: list[str], model: str
) -> None:
    _, repo = _world(tmp_path)
    runner = FakeRunner(lambda call: failed("stop", "none"))
    monkeypatch.setattr(routing, "load_adapter", lambda name: runner)
    monkeypatch.chdir(repo)
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)

    cli.main(["deliver", "run", PHASE, *argv])

    assert _models(runner) == [model]


def _writes(project: Project, repo: Path) -> object:
    return (
        sorted((record["id"], record["revision"]) for record in project.records()),
        git(repo, "branch", "--list"),
        (repo / ".worktrees").exists(),
        (repo / ".git" / "orchestra").exists(),
    )


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--prefer", "nine"], "unknown runner: nine"),
        (["--exclude", "one", "--exclude", "nine"], "unknown runner: nine"),
        (["--runner", "nine"], "unknown runner: nine"),
        (["--runner", "one", "--prefer", "two"], "--runner cannot be used with"),
        (["--runner", "one", "--exclude", "two"], "--runner cannot be used with"),
    ],
)
def test_a_bad_flag_exits_two_before_any_write(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    message: str,
) -> None:
    project, repo = _world(tmp_path)
    before = _writes(project, repo)
    monkeypatch.chdir(repo)
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)

    assert cli.main(["deliver", "run", PHASE, *argv]) == 2

    assert message in capsys.readouterr().err
    assert _writes(project, repo) == before


def test_an_unknown_name_on_a_resumed_run_is_refused_from_the_phase_worktree(
    tmp_path: Path,
) -> None:
    project, repo = _world(tmp_path)
    start_run(project, repo, FakeRunner())
    before = _writes(project, repo)

    with pytest.raises(Refused, match="unknown runner: nine"):
        start_run(project, repo, FakeRunner(), flags=RunnerFlags(runner="nine"))

    assert _writes(project, repo) == before


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["--runner", "one"], "needs gpu and --runner one"),
        (["--exclude", "two"], "needs gpu and --exclude two"),
    ],
)
def test_the_needs_check_applies_the_flags(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    message: str,
) -> None:
    _, repo = _world(tmp_path, {"needs": ["gpu"]})
    monkeypatch.chdir(repo)
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)

    assert cli.main(["deliver", "run", PHASE, *argv]) == 2

    assert message in capsys.readouterr().err
