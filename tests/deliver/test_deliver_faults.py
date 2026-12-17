from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import pytest
from deliver_run_support import (
    CLEAN_CHECK,
    Call,
    FakeClock,
    FakeRunner,
    failed,
    start_run,
    write_tasks,
)
from deliver_support import BLUEPRINT_BODY, PHASE, add_blueprint, add_item, git, make_world

from orchestra import cli
from orchestra.canon.agent_config import load_agent_settings
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject
from orchestra.conductor.agents import AgentResult, ErrorKind
from orchestra.conductor.agents.ledger import JobEnd, Ledger, ledger_path
from orchestra.score.planning.work_item import read_work_item
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.context import JobFailed, Run
from orchestra.stage.deliver.guard import UnsafeJob
from orchestra.stage.deliver.routing import NoRunner, task_route

_RUNNERS = ("one", "two", "three", "special")


def _agents(light: tuple[str, ...] = ("one", "two"), *, settings: str = "") -> str:
    runners = "".join(
        f'[agents.runners.{name}]\nadapter = "claude-cli"\nmodel = "{name}"\n' for name in _RUNNERS
    )
    return (
        f'\n[agents]\ntier_order = ["light", "heavy"]\n{settings}\n{runners}'
        f'[agents.tiers.light]\npool = {json.dumps(light)}\npolicy = "preference"\n'
        '[agents.tiers.heavy]\npool = ["three"]\npolicy = "preference"\n'
        '[agents.profiles.picky]\npool = ["special"]\n'
        '[agents.sizes]\nXS = "light"\nS = "light"\nM = "light"\nL = "heavy"\nXL = "heavy"\n'
        '[agents.roles]\nrepair = "light"\nreview = "heavy"\n'
    )


def _world(
    tmp_path: Path,
    config: str,
    items: Mapping[str, Mapping[str, str | list[str]]] | None = None,
) -> tuple[Project, Path]:
    project, repo = make_world(
        tmp_path, items={}, blueprint=False, config=CLEAN_CHECK + "\n" + config
    )
    for slug, routing in (items or {"a": {}}).items():
        add_item(project, slug, executor="subagent", routing=routing)
    add_blueprint(project)
    return project, repo


def _faulty(kind: ErrorKind, *broken: str) -> FakeRunner:
    def behave(call: Call) -> AgentResult | None:
        if call.model in broken:
            for root in call.tasks.values():
                (root / f"partial-{call.model}.txt").write_text("partial\n")
            return failed("fault", kind)
        write_tasks(call)
        return None

    return FakeRunner(behave)


def _models(runner: FakeRunner) -> list[str | None]:
    return [call.model for call in runner.calls]


def _jobs(repo: Path) -> list[JsonObject]:
    text = (repo / ".git" / "orchestra" / "deliver" / PHASE / "jobs.jsonl").read_text()
    return [
        row for row in (json.loads(line) for line in text.splitlines()) if row.get("event") == "end"
    ]


def _moves(payload: JsonObject) -> list[str]:
    moves = payload["tier_moves"]
    assert isinstance(moves, list)
    return [str(move) for move in moves]


def _pause(repo: Path, clock: FakeClock, *runners: str) -> None:
    ledger = Ledger(ledger_path(repo), clock.time)
    for name in runners:
        for _ in range(3):
            ledger.end(ledger.start(name, (name,)), name, "crash")


def _job(run: Run) -> str:
    tree = run.ready.place.worktree
    route = run.role_route("repair")
    return run.job("repair", "lane", "prompt", tree, route=route).runner


@pytest.mark.parametrize("kind", ["rate_limit", "auth", "crash", "output"])
def test_a_runner_fault_runs_the_job_again_on_another_runner(
    tmp_path: Path, kind: ErrorKind
) -> None:
    project, repo = _world(tmp_path, _agents())
    runner = _faulty(kind, "one")
    run = start_run(project, repo, runner)

    assert build(run) is None

    assert _models(runner) == ["one", "two"]
    assert [(job["runner"], job["error_kind"]) for job in _jobs(repo)] == [
        ("one", kind),
        ("two", "none"),
    ]
    (report,) = project.list("conductor:execution-report")
    assert report["payload"]["runner"] == "two"
    assert report["payload"]["dropped"] == ["one: failed"]
    assert (run.ready.place.worktree / "partial-one.txt").exists()


def test_parallel_jobs_retry_in_their_own_copies(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, _agents(), {"a": {}, "b": {}})
    run = start_run(project, repo, _faulty("output", "one"))

    assert build(run) is None

    tree = run.ready.place.worktree
    assert all((tree / name).exists() for name in ("a.txt", "b.txt", "partial-one.txt"))


def test_a_model_failure_gets_no_retry(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, _agents())
    runner = _faulty("none", "one")

    with pytest.raises(JobFailed, match="error kind none"):
        build(start_run(project, repo, runner))

    assert _models(runner) == ["one"]


@pytest.mark.parametrize("breaks", ["head", "primary checkout"])
def test_an_unsafe_attempt_is_never_retried(tmp_path: Path, breaks: str) -> None:
    extra = '[deliver]\nsandbox = "off"\n' if breaks == "primary checkout" else ""
    project, repo = _world(tmp_path, extra + _agents())

    def behave(call: Call) -> AgentResult:
        if breaks == "head":
            git(call.cwd, "commit", "-q", "--allow-empty", "-m", "moved")
        else:
            (repo / "stray.txt").write_text("x\n")
        return failed("fault")

    runner = FakeRunner(behave)

    with pytest.raises(UnsafeJob):
        build(start_run(project, repo, runner))

    assert _models(runner) == ["one"]


def test_a_later_run_honors_a_pause_until_the_cooldown_ends(tmp_path: Path) -> None:
    config = _agents(settings="pause_after_faults = 2\ncooldown_s = 100\n")
    project, repo = _world(tmp_path, config)
    clock = FakeClock()
    faulty = _faulty("crash", "one")
    first = start_run(project, repo, faulty, clock=clock)
    assert [_job(first), _job(first)] == ["two", "two"]
    healthy = FakeRunner()
    second = start_run(project, repo, healthy, clock=clock)

    assert _job(second) == "two"
    clock.now += 100
    assert _job(second) == "one"

    assert _models(faulty) == ["one", "two", "one", "two"]
    assert clock.sleeps == []


def test_a_short_wait_for_a_paused_runner_stays_in_the_tier(tmp_path: Path) -> None:
    config = _agents(("one",), settings="quota_wait_max_s = 100\ncooldown_s = 100\n")
    project, repo = _world(tmp_path, config)
    clock = FakeClock()
    _pause(repo, clock, "one")
    runner = FakeRunner()

    assert build(start_run(project, repo, runner, clock=clock)) is None

    assert clock.sleeps == [100]
    assert _models(runner) == ["one"]
    assert _jobs(repo)[0]["tier_moves"] == []


def test_a_wait_over_the_maximum_moves_the_job_up_a_tier(tmp_path: Path) -> None:
    config = _agents(("one",), settings="quota_wait_max_s = 99\ncooldown_s = 100\n")
    project, repo = _world(tmp_path, config)
    clock = FakeClock()
    _pause(repo, clock, "one")
    runner = FakeRunner()

    assert build(start_run(project, repo, runner, clock=clock)) is None

    assert clock.sleeps == []
    assert _models(runner) == ["three"]
    (report,) = project.list("conductor:execution-report")
    assert report["payload"]["tier_moves"] == [
        "light -> heavy: the wait passes quota_wait_max_s 99"
    ]


def test_a_job_that_fails_on_every_runner_of_a_pool_moves_up_a_tier(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, _agents())
    runner = _faulty("crash", "one", "two")

    assert build(start_run(project, repo, runner)) is None

    assert _models(runner) == ["one", "two", "three"]
    assert _jobs(repo)[-1]["tier_moves"] == ["light -> heavy: every capable runner failed the job"]


def test_a_fault_on_every_runner_fails_the_run_with_its_error_kind(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, _agents())
    runner = _faulty("auth", *_RUNNERS)

    with pytest.raises(JobFailed, match="error kind auth"):
        build(start_run(project, repo, runner))

    assert _models(runner) == ["one", "two", "three"]


def test_a_long_pause_at_the_top_tier_exits_two(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project, repo = _world(tmp_path, _agents(settings="quota_wait_max_s = 0\n"))
    ledger = Ledger(ledger_path(repo))
    for name in ("one", "two", "three"):
        for _ in range(3):
            ledger.end(ledger.start(name, (name,)), name, "crash")
    monkeypatch.chdir(repo)
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)

    assert cli.main(["deliver", "run", PHASE]) == 2

    assert "no runner can take the job" in capsys.readouterr().err
    with pytest.raises(NoRunner):
        build(start_run(project, repo, FakeRunner()))


def _stays_broken(call: Call) -> None:
    for root in call.tasks.values():
        with (root / "BROKEN").open("a") as broken:
            broken.write(f"{call.model}\n")


@pytest.mark.parametrize(
    ("routing", "expected", "moves"),
    [
        (
            {"size": "S"},
            ["one", "one", "three"],
            ["light -> heavy: task land refused a 2 times"],
        ),
        (
            {"size": "S", "profile": "picky"},
            ["special", "special", "three"],
            ["light -> heavy: task land refused a 2 times"],
        ),
        ({"size": "L"}, ["three", "three", "three"], []),
    ],
)
def test_the_fix_job_after_a_second_refusal_runs_one_tier_up(
    tmp_path: Path, routing: Mapping[str, str], expected: list[str], moves: list[str]
) -> None:
    project, repo = _world(tmp_path, _agents(), {"a": routing})
    runner = FakeRunner(_stays_broken)

    assert build(start_run(project, repo, runner)) is not None

    assert runner.roles() == ["build", "fix", "fix"]
    assert _models(runner) == expected
    assert _jobs(repo)[-1]["tier_moves"] == moves
    reports = project.list("conductor:execution-report")
    assert [move for report in reports for move in _moves(report["payload"])] == moves


def test_refusals_of_an_earlier_run_count_toward_the_tier_move(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, "[deliver]\nfix_retries = 1\n")
    config = repo / "orchestra.toml"
    config.write_text(config.read_text() + _agents())
    git(repo, "commit", "-qam", "agents")
    runner = FakeRunner(_stays_broken)
    assert build(start_run(project, repo, runner)) is not None

    assert build(start_run(project, repo, runner)) is not None

    assert _models(runner) == ["one", "one", "three", "three"]


def _three_tiers(*, settings: str = "") -> str:
    config = _agents(("one",), settings=settings)
    return (
        config.replace('["light", "heavy"]', '["light", "heavy", "max"]')
        + '[agents.tiers.max]\npool = ["two"]\npolicy = "preference"\n'
    )


def test_the_tier_move_starts_from_the_tier_of_the_refused_jobs(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, _three_tiers(settings="quota_wait_max_s = 0\n"))
    clock = FakeClock()
    _pause(repo, clock, "one")
    runner = FakeRunner(_stays_broken)

    assert build(start_run(project, repo, runner, clock=clock)) is not None

    assert _models(runner) == ["three", "three", "two"]
    assert _jobs(repo)[-1]["tier_moves"] == [
        "light -> heavy: the wait passes quota_wait_max_s 0",
        "heavy -> max: task land refused a 2 times",
    ]


def test_later_fix_jobs_stay_one_tier_up(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, "[deliver]\nfix_retries = 3\n" + _three_tiers())
    runner = FakeRunner(_stays_broken)

    assert build(start_run(project, repo, runner)) is not None

    assert _models(runner) == ["one", "one", "three", "three"]


def test_a_blocked_report_is_not_a_refusal(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, "[deliver]\nfix_retries = 1\n" + _agents())
    blocked = FakeRunner(lambda call: "BLOCKED a: the contract is wrong")
    assert build(start_run(project, repo, blocked)) is not None
    (blueprint,) = project.list("score:blueprint")
    project.supersede(
        blueprint["id"],
        record_type="score:blueprint",
        body=BLUEPRINT_BODY.replace("## Architecture", "Replanned.\n\n## Architecture"),
        expected_revision=blueprint["revision"],
    )
    runner = FakeRunner(_stays_broken)

    assert build(start_run(project, repo, runner)) is not None

    assert _models(runner) == ["one", "one"]


def test_an_exception_from_the_driver_is_not_a_runner_fault(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, _agents())

    def interrupted(call: Call) -> AgentResult:
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _job(start_run(project, repo, FakeRunner(interrupted)))

    lines = Ledger(ledger_path(repo)).lines()
    ends = [line for line in lines if isinstance(line, JobEnd)]
    assert len(ends) == 1
    assert ends[0].error_kind == "none"


def test_a_route_with_an_undefined_profile_names_the_task_and_the_profile(
    tmp_path: Path,
) -> None:
    project, repo = _world(tmp_path, _agents())
    run = start_run(project, repo, FakeRunner())
    (item,) = run.items()

    with pytest.raises(NoRunner, match="task a names an undefined profile: gone"):
        task_route(run.router.settings, replace(item, profile="gone"))


def test_an_unsized_work_item_routes_to_the_medium_tier(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, _agents())
    (record,) = project.list("score:work-item")
    item = read_work_item(record)
    settings = load_agent_settings(repo, repo)
    settings = replace(settings, sizes={**dict.fromkeys(settings.sizes, "light"), "M": "heavy"})

    assert item.size is None
    assert task_route(settings, item).tier == "heavy"


def test_a_blank_size_is_refused_instead_of_routed_as_medium(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, _agents())
    (record,) = project.list("score:work-item")
    item = replace(read_work_item(record), size="")
    settings = load_agent_settings(repo, repo)

    with pytest.raises(RecordShapeError, match="size"):
        task_route(settings, item)


def test_a_later_run_moves_up_without_fix_retries(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, "[deliver]\nfix_retries = 0\n" + _agents())
    runner = FakeRunner(_stays_broken)

    for _ in range(3):
        assert build(start_run(project, repo, runner)) is not None

    assert _models(runner) == ["one", "one", "three"]
    assert _jobs(repo)[-1]["tier_moves"] == ["light -> heavy: task land refused a 2 times"]


def test_a_later_run_moves_up_from_the_tier_of_the_refused_jobs(tmp_path: Path) -> None:
    config = "[deliver]\nfix_retries = 1\n" + _three_tiers(settings="quota_wait_max_s = 0\n")
    project, repo = _world(tmp_path, config)
    clock = FakeClock()
    _pause(repo, clock, "one")
    runner = FakeRunner(_stays_broken)
    assert build(start_run(project, repo, runner, clock=clock)) is not None
    clock.now += 10_000

    assert build(start_run(project, repo, runner, clock=clock)) is not None

    assert _models(runner) == ["three", "three", "two", "two"]
