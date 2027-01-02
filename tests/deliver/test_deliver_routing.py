from __future__ import annotations

import io
import json
import time
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import pytest
from deliver_run_support import (
    PHASE_CHECKS,
    REVIEW_PASS,
    Call,
    FakeClock,
    FakeRunner,
    needs_work,
    start_run,
    write_tasks,
)
from deliver_support import PHASE, add_blueprint, add_item, make_world

from orchestra import cli
from orchestra.canon.project import Project
from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents import READ_ONLY_ROLES, AgentJob, AgentResult, JobRole
from orchestra.conductor.agents.ledger import JobEnd, Ledger, ledger_path
from orchestra.conductor.agents.telemetry import read_events
from orchestra.config.agent_config import RunnerSpec
from orchestra.stage.deliver import deliver, preflight
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.routing import NoRunner, Router, role_route
from orchestra.views.cli import architecture_context, render_brief
from tests.deliver.test_deliver_finish import OUTCOME

_TIERS = ("light", "standard", "heavy", "mender", "judge", "scribe")


def _agents(*, outcome: bool = True) -> str:
    runners = "".join(
        f'[agents.runners.{tier}]\nadapter = "claude-cli"\nmodel = "{tier}-model"\n'
        + ('tags = ["gpu"]\n' if tier == "heavy" else "")
        for tier in _TIERS
    )
    tiers = "".join(
        f'[agents.tiers.{tier}]\npool = ["{tier}"]\npolicy = "preference"\n' for tier in _TIERS
    )
    return (
        f"\n[agents]\ntier_order = {json.dumps(_TIERS)}\n{runners}{tiers}"
        '[agents.sizes]\nXS = "light"\nS = "light"\nM = "standard"\nL = "heavy"\nXL = "heavy"\n'
        '[agents.roles]\nrepair = "mender"\nreview = "judge"\n'
        + ('outcome = "scribe"\n' if outcome else "")
        + "[agents.profiles.careful]\nmin_context = 1000\n"
    )


_TASK_LEVEL = '\n[levels.task]\ntrigger = "task-close"\nbudget = 60\nchecks = ["clean"]\n'
Items = Mapping[str, Mapping[str, str | list[str]]]


def _world(
    tmp_path: Path, items: Items, config: str, executor: str = "subagent"
) -> tuple[Project, Path]:
    project, repo = make_world(tmp_path, items={}, blueprint=False, config=config)
    for slug, routing in items.items():
        add_item(project, slug, executor=executor, routing=routing)
    add_blueprint(project)
    return project, repo


def _models(runner: FakeRunner) -> list[tuple[JobRole, str, str | None]]:
    return sorted((call.role, "+".join(sorted(call.tasks)), call.model) for call in runner.calls)


def _jobs(repo: Path) -> list[dict[str, object]]:
    text = (repo / ".git" / "orchestra" / "deliver" / PHASE / "jobs.jsonl").read_text()
    return [
        row for row in (json.loads(line) for line in text.splitlines()) if row.get("event") == "end"
    ]


def test_each_job_role_takes_its_route(tmp_path: Path) -> None:
    _, repo = _world(
        tmp_path,
        {"a": {"size": "S"}, "b": {"size": "L"}},
        PHASE_CHECKS + _TASK_LEVEL + '\n[land]\nadapter = "none"\n' + _agents(),
    )
    reviews = [needs_work(), REVIEW_PASS]

    def behave(call: Call) -> str | None:
        if call.role == "review":
            return reviews.pop(0)
        if call.role == "outcome":
            return OUTCOME
        if call.role == "resolve":
            (call.cwd / "base.txt").write_text("a and b\n")
        elif call.role == "repair":
            (call.cwd / "repaired.txt").write_text("yes\n")
        elif call.role == "fix":
            (call.cwd / "BROKEN").unlink()
        else:
            for task, root in call.tasks.items():
                (root / "base.txt").write_text(f"{task}\n")
                if task == "a":
                    (root / "BROKEN").write_text("x\n")
        return None

    runner = FakeRunner(behave)

    deliver(
        Workspace.resolve(repo),
        repo,
        PHASE,
        stream=io.StringIO(),
        render_brief=render_brief,
        architecture_context=architecture_context,
        adapter_for=lambda spec: runner,
        cwd=repo,
    )

    assert {(str(job["role"]), str(job["runner"])) for job in _jobs(repo)} == {
        ("build", "light"),
        ("build", "heavy"),
        ("fix", "light"),
        ("resolve", "heavy"),
        ("repair", "mender"),
        ("review", "judge"),
        ("outcome", "scribe"),
    }
    assert {call.model for call in runner.calls if call.role == "review"} == {"judge-model"}


@pytest.mark.parametrize(("outcome", "tier"), [(True, "scribe"), (False, "judge")])
def test_the_outcome_job_falls_back_to_the_review_tier(
    tmp_path: Path, outcome: bool, tier: str
) -> None:
    project, repo = make_world(tmp_path, config=_agents(outcome=outcome))

    agents = preflight.prepare(project, repo, PHASE).agents

    assert role_route(agents, "outcome").tier == tier


def test_agents_roles_accepts_tour(tmp_path: Path) -> None:
    config = _agents(outcome=False).replace(
        '[agents.roles]\nrepair = "mender"\nreview = "judge"\n',
        '[agents.roles]\nrepair = "mender"\nreview = "judge"\ntour = "scribe"\n',
    )
    project, repo = make_world(tmp_path, config=config)

    agents = preflight.prepare(project, repo, PHASE).agents

    assert agents.roles["tour"] == "scribe"


@pytest.mark.parametrize(("extra", "tier"), [('triage = "scribe"\n', "scribe"), ("", "judge")])
def test_the_triage_job_takes_its_role_or_the_review_tier(
    tmp_path: Path, extra: str, tier: str
) -> None:
    config = _agents(outcome=False).replace("[agents.profiles", f"{extra}[agents.profiles")
    project, repo = make_world(tmp_path, config=config)

    agents = preflight.prepare(project, repo, PHASE).agents

    assert "triage" in READ_ONLY_ROLES
    assert role_route(agents, "triage").tier == tier


@pytest.mark.parametrize(("extra", "tier"), [('plan = "scribe"\n', "scribe"), ("", "judge")])
def test_the_plan_job_takes_its_role_or_the_review_tier(
    tmp_path: Path, extra: str, tier: str
) -> None:
    config = _agents(outcome=False).replace("[agents.profiles", f"{extra}[agents.profiles")
    project, repo = make_world(tmp_path, config=config)

    agents = preflight.prepare(project, repo, PHASE).agents

    assert "plan" in READ_ONLY_ROLES
    assert role_route(agents, "plan").tier == tier


@pytest.mark.parametrize(("extra", "tier"), [('tour = "scribe"\n', "scribe"), ("", "judge")])
def test_the_tour_job_takes_its_role_or_the_review_tier(
    tmp_path: Path, extra: str, tier: str
) -> None:
    config = _agents(outcome=False).replace("[agents.profiles", f"{extra}[agents.profiles")
    project, repo = make_world(tmp_path, config=config)

    agents = preflight.prepare(project, repo, PHASE).agents

    assert "tour" not in READ_ONLY_ROLES
    assert role_route(agents, "tour").tier == tier


def test_inline_tasks_share_a_batch_job_only_when_their_routes_are_equal(tmp_path: Path) -> None:
    project, repo = _world(
        tmp_path,
        {"a": {"size": "XS"}, "b": {"size": "S"}, "c": {"size": "L"}, "d": {}},
        '[deliver]\nsandbox = "off"\n' + _agents(),
        executor="inline",
    )
    cwds: list[bool] = []

    def behave(call: Call) -> None:
        cwds.append(call.cwd.is_relative_to(repo))
        write_tasks(call)

    runner = FakeRunner(behave)
    run = start_run(project, repo, runner)

    assert build(run) is None

    assert _models(runner) == [
        ("batch", "a+b", "light-model"),
        ("build", "c", "heavy-model"),
        ("build", "d", "standard-model"),
    ]
    assert cwds == [False, False, False]
    assert all((run.ready.place.worktree / f"{task}.txt").exists() for task in "abcd")


def test_the_adapter_and_model_of_a_job_come_from_its_runner(tmp_path: Path) -> None:
    config = _agents().replace(
        'adapter = "claude-cli"\nmodel = "light-model"', 'adapter = "codex"\nmodel = "mini"'
    )
    project, repo = _world(tmp_path, {"a": {"size": "S"}}, config)
    picked: list[tuple[str, str | None]] = []

    class Recording:
        def __init__(self, spec: RunnerSpec) -> None:
            self.spec = spec

        def run(self, job: AgentJob) -> AgentResult:
            picked.append((self.spec.adapter, job.model))
            (job.cwd / "a.txt").write_text("a\n")
            return AgentResult("ok", "none", "done", self.spec.adapter, model=job.model)

    deliver_run = start_run(project, repo, FakeRunner())
    router = Router(
        deliver_run.ready.agents,
        Ledger(ledger_path(repo)),
        Recording,
        progress=deliver_run.progress,
    )

    assert build(replace(deliver_run, router=router)) is None

    assert picked == [("codex", "mini")]
    (report,) = project.list("conductor:execution-report")
    assert (report["payload"]["runner"], report["payload"]["model"]) == ("light", "mini")


def test_parallel_jobs_see_the_runner_that_the_other_took(tmp_path: Path) -> None:
    config = _agents().replace(
        'pool = ["light"]\npolicy = "preference"',
        'pool = ["light", "standard"]\npolicy = "least-used"',
    )
    project, repo = _world(tmp_path, {"a": {"size": "S"}, "b": {"size": "S"}}, config)
    runner = FakeRunner()

    assert build(start_run(project, repo, runner)) is None

    assert sorted(str(call.model) for call in runner.calls) == ["light-model", "standard-model"]


def test_needs_that_only_a_higher_tier_meets_move_the_job_up_and_are_recorded(
    tmp_path: Path,
) -> None:
    project, repo = _world(tmp_path, {"a": {"size": "S", "needs": ["gpu"]}}, _agents())

    assert build(start_run(project, repo, FakeRunner())) is None

    expected = {
        "runner": "heavy",
        "pool": ["heavy"],
        "policy": "preference",
        "dropped": ["light: needs", "standard: needs"],
        "tier_moves": [
            "light -> standard: no runner passes needs",
            "standard -> heavy: no runner passes needs",
        ],
    }
    (job,) = _jobs(repo)
    assert {name: job[name] for name in expected} == expected
    (report,) = project.list("conductor:execution-report")
    assert {name: report["payload"][name] for name in expected} == expected


def test_a_long_pause_of_the_top_tier_stops_the_run(tmp_path: Path) -> None:
    config = _agents().replace("[agents]\n", "[agents]\nquota_wait_max_s = 0\n")
    project, repo = _world(tmp_path, {"a": {"size": "S"}}, config)
    ledger = Ledger(ledger_path(repo))
    for tier in _TIERS:
        for _ in range(3):
            ledger.end(ledger.start(tier, (tier,)), tier, "crash")
    clock = FakeClock(now=time.time())
    runner = FakeRunner()

    with pytest.raises(NoRunner, match="light: paused"):
        build(start_run(project, repo, runner, clock=clock))

    assert runner.calls == []


@pytest.mark.parametrize(
    ("routing", "message"),
    [
        ({"profile": "missing"}, "task a names an undefined profile: missing"),
        ({"needs": ["gpu", "tpu"]}, "task a: no runner of its route meets needs gpu, tpu"),
        ({"profile": "careful"}, "min_context 1000 of profile careful"),
    ],
)
def test_a_task_that_no_runner_can_take_exits_two_and_writes_no_record(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    routing: Mapping[str, str | list[str]],
    message: str,
) -> None:
    project, repo = _world(tmp_path, {"a": routing}, _agents())
    before = sorted((record["id"], record["revision"]) for record in project.records())
    monkeypatch.chdir(repo)
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)

    assert cli.main(["deliver", "run", PHASE]) == 2

    assert message in capsys.readouterr().err
    assert sorted((record["id"], record["revision"]) for record in project.records()) == before


def test_the_local_agents_of_the_primary_checkout_reach_the_run(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, config=_agents())
    (repo / "orchestra.local.toml").write_text('[agents.runners.light]\nmodel = "local"\n')

    assert preflight.prepare(project, repo, PHASE).agents.runners["light"].model == "local"


def test_an_adapter_exception_counts_as_a_crash_fault(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": {"size": "S"}}, _agents())

    def explode(call: Call) -> None:
        raise RuntimeError("adapter failed")

    with pytest.raises(RuntimeError, match="adapter failed"):
        build(start_run(project, repo, FakeRunner(explode)))

    ends = [line for line in Ledger(ledger_path(repo)).lines() if isinstance(line, JobEnd)]
    assert ends and all(end.error_kind == "crash" for end in ends)
    faults = [event for event in read_events(repo, PHASE) if event.kind == "FAULT"]
    assert faults and all(event.issue == "crash" for event in faults)
    assert all("RuntimeError" in (event.excerpt or "") for event in faults)
