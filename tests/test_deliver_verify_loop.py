from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path

import pytest
from deliver_run_support import (
    PHASE_CHECKS,
    REVIEW_PASS,
    Call,
    FakeRunner,
    failed,
    needs_work,
    start_run,
    write_tasks,
)
from deliver_support import PHASE, make_world

from orchestra.canon.project import Project
from orchestra.conductor.agents import AgentResult
from orchestra.conductor.landing import gate
from orchestra.conductor.landing.repair_round import RepairFailure, start_repair_round
from orchestra.conductor.verification.repair_pass import phase_repair_passes
from orchestra.stage.deliver import verify_loop
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.context import JobFailed, Run
from orchestra.stage.deliver.verify_loop import verify

Repair = Callable[[Call], str | AgentResult | None]


def _remove_broken(call: Call) -> None:
    (call.cwd / "BROKEN").unlink()


def _behaviour(
    *, broken: bool = False, repair: Repair = _remove_broken, reviews: list[str] | None = None
) -> Callable[[Call], str | AgentResult | None]:
    verdicts = list(reviews or [REVIEW_PASS])

    def behave(call: Call) -> str | AgentResult | None:
        if call.role == "review":
            return verdicts.pop(0) if len(verdicts) > 1 else verdicts[0]
        if call.role == "repair":
            return repair(call)
        write_tasks(call)
        if broken:
            (call.cwd / "BROKEN").write_text("x\n")
        return None

    return behave


def _built(
    tmp_path: Path, runner: FakeRunner, *, config: str = PHASE_CHECKS
) -> tuple[Project, Path, Run]:
    project, repo = make_world(tmp_path, config=config)
    run = start_run(project, repo, runner)
    assert build(run) is None
    return project, repo, run


def _snapshot(project: Project) -> list[str]:
    return sorted(record["id"] for record in project.records())


def _results(project: Project) -> list[tuple[str, str]]:
    return sorted(
        (str(record["payload"]["check"]), str(record["payload"]["result"]))
        for record in project.list("tuner:check-run")
        if record["payload"].get("trigger") == "phase-verify"
    )


def test_a_passing_phase_records_its_checks_and_review_and_holds_the_gate(tmp_path: Path) -> None:
    runner = FakeRunner(_behaviour())
    project, _, run = _built(tmp_path, runner)

    assert verify(run) is None

    assert runner.roles() == ["build", "review"]
    assert _results(project) == [("clean", "pass"), ("review", "pass")]
    review = runner.calls[-1]
    assert review.cwd == run.ready.place.worktree
    assert "phase-end reviewer" in review.prompt and "a.txt" in review.prompt
    terms = gate.gate_terms(project, PHASE, head_worktree=run.ready.place.worktree)
    assert gate.missing_terms(terms) == []


def test_a_blocking_failure_is_repaired_and_verified_again(tmp_path: Path) -> None:
    runner = FakeRunner(_behaviour(broken=True))
    project, _, run = _built(tmp_path, runner)

    assert verify(run) is None

    assert runner.roles() == ["build", "repair", "review"]
    assert "test ! -e BROKEN" in runner.calls[1].prompt
    (done,) = phase_repair_passes(project.records(), PHASE)
    assert (done.outcome, done.addressed) == ("repaired", ("check:clean",))
    assert _results(project) == [("clean", "fail"), ("clean", "pass"), ("review", "pass")]


def test_a_review_that_needs_work_is_repaired_with_its_findings(tmp_path: Path) -> None:
    def repair(call: Call) -> None:
        (call.cwd / "greeting.txt").write_text("hi\n")

    runner = FakeRunner(_behaviour(repair=repair, reviews=[needs_work(), REVIEW_PASS]))
    _, _, run = _built(tmp_path, runner)

    assert verify(run) is None

    assert runner.roles() == ["build", "review", "repair", "review"]
    assert "observed: a is silent" in runner.calls[2].prompt


def test_a_failure_that_stays_trips_the_breaker(tmp_path: Path) -> None:
    def repair(call: Call) -> None:
        (call.cwd / "attempt.txt").write_text("again\n")

    runner = FakeRunner(_behaviour(broken=True, repair=repair))
    project, _, run = _built(tmp_path, runner)

    blocker = verify(run)

    assert blocker is not None
    assert blocker.startswith("repair stopped (stalled):")
    assert len(phase_repair_passes(project.records(), PHASE)) == 1


def test_a_repair_that_changes_nothing_ends_without_looping(tmp_path: Path) -> None:
    runner = FakeRunner(_behaviour(broken=True, repair=lambda call: None))
    _, _, run = _built(tmp_path, runner)

    blocker = verify(run)

    assert blocker is not None
    assert "fixed none of its 1 failures" in blocker
    assert runner.roles() == ["build", "repair"]


def _touch(call: Call) -> None:
    (call.cwd / "BROKEN").unlink(missing_ok=True)
    (call.cwd / f"repair-{len(list(call.cwd.glob('repair-*')))}.txt").write_text("x\n")


def test_a_review_finding_after_a_check_repair_gets_its_own_round(tmp_path: Path) -> None:
    runner = FakeRunner(_behaviour(broken=True, repair=_touch, reviews=[needs_work(), REVIEW_PASS]))
    project, _, run = _built(tmp_path, runner)

    assert verify(run) is None

    assert runner.roles() == ["build", "repair", "review", "repair", "review"]
    assert len(phase_repair_passes(project.records(), PHASE)) == 2


def test_a_new_review_finding_gets_another_round(tmp_path: Path) -> None:
    second = needs_work().replace("requirement: R1", "requirement: R1 again")
    runner = FakeRunner(_behaviour(repair=_touch, reviews=[needs_work(), second, REVIEW_PASS]))
    _, _, run = _built(tmp_path, runner)

    assert verify(run) is None

    assert runner.roles() == ["build", "review", "repair", "review", "repair", "review"]


def test_a_review_finding_that_stays_trips_the_breaker(tmp_path: Path) -> None:
    runner = FakeRunner(_behaviour(repair=_touch, reviews=[needs_work()]))
    _, _, run = _built(tmp_path, runner)

    blocker = verify(run)

    assert blocker is not None
    assert "fixed none of its 1 failures" in blocker
    assert runner.roles() == ["build", "review", "repair", "review"]


def test_a_blocking_judgment_goes_to_a_human_without_a_repair(tmp_path: Path) -> None:
    runner = FakeRunner(_behaviour(reviews=[needs_work("judgment")]))
    project, _, run = _built(tmp_path, runner)

    assert verify(run) == "the review needs a human decision: R1: a is silent"

    assert runner.roles() == ["build", "review"]
    assert phase_repair_passes(project.records(), PHASE) == []


def test_parallel_repair_lanes_work_in_private_copies_when_sandbox_is_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def repair(call: Call) -> None:
        lane = next(iter(call.tasks))
        (call.cwd / f"{lane}.txt").write_text("repaired\n")
        if (call.cwd / "BROKEN").exists():
            (call.cwd / "BROKEN").unlink()

    runner = FakeRunner(_behaviour(broken=True, repair=repair))
    config = PHASE_CHECKS.replace("poll_interval_s = 1", 'poll_interval_s = 1\nsandbox = "off"')
    _, repo, run = _built(tmp_path, runner, config=config)
    failures = [
        RepairFailure(f"finding:{name}", "finding", name, (f"{name}.py",)) for name in ("x", "y")
    ]
    monkeypatch.setattr(
        verify_loop, "start_repair_round", partial(start_repair_round, failures=failures)
    )

    assert verify(run) is None

    repairs = [call for call in runner.calls if call.role == "repair"]
    assert len(repairs) == 2
    assert not any(call.cwd.is_relative_to(repo) for call in repairs)
    assert [list(call.tasks.values()) for call in repairs] == [[call.cwd] for call in repairs]
    tree = run.ready.place.worktree
    assert (tree / "lane-1.txt").exists() and (tree / "lane-2.txt").exists()


def test_parallel_repair_lanes_run_directly_in_real_worktrees_when_sandboxed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def repair(call: Call) -> None:
        assert call.sandbox is True
        lane = next(iter(call.tasks))
        (call.cwd / f"{lane}.txt").write_text("repaired\n")
        if (call.cwd / "BROKEN").exists():
            (call.cwd / "BROKEN").unlink()

    runner = FakeRunner(_behaviour(broken=True, repair=repair))
    _, repo, run = _built(tmp_path, runner)
    failures = [
        RepairFailure(f"finding:{name}", "finding", name, (f"{name}.py",)) for name in ("x", "y")
    ]
    monkeypatch.setattr(
        verify_loop, "start_repair_round", partial(start_repair_round, failures=failures)
    )

    assert verify(run) is None

    repairs = [call for call in runner.calls if call.role == "repair"]
    assert len(repairs) == 2
    assert all(call.cwd.is_relative_to(repo / ".worktrees") for call in repairs)
    tree = run.ready.place.worktree
    assert (tree / "lane-1.txt").exists() and (tree / "lane-2.txt").exists()


def test_a_repair_job_that_hits_the_contract_records_a_contradiction(tmp_path: Path) -> None:
    runner = FakeRunner(
        _behaviour(broken=True, repair=lambda call: "BLOCKED lane-1: R1 forbids the fix")
    )
    project, _, run = _built(tmp_path, runner)

    assert verify(run) == "repair lane-1: R1 forbids the fix"

    (done,) = phase_repair_passes(project.records(), PHASE)
    assert done.outcome == "contract-contradiction"


def test_a_recorded_contradiction_blocks_until_a_newer_blueprint(tmp_path: Path) -> None:
    def repair(call: Call) -> str:
        (call.cwd / "BROKEN").unlink()
        return "BLOCKED lane-1: R1 forbids the fix"

    project, repo, run = _built(tmp_path, FakeRunner(_behaviour(broken=True, repair=repair)))
    assert verify(run) == "repair lane-1: R1 forbids the fix"
    runner = FakeRunner(_behaviour())

    assert verify(start_run(project, repo, runner)) == "repair lane-1: R1 forbids the fix"
    assert runner.calls == []

    planned = project.resolve("score:blueprint", PHASE)
    project.supersede(
        planned["id"],
        record_type="score:blueprint",
        body=(planned.get("body") or "").replace("- base.txt", "- a.txt"),
    )

    assert verify(start_run(project, repo, runner)) is None


def test_a_second_verify_reuses_the_recorded_results(tmp_path: Path) -> None:
    project, repo, run = _built(tmp_path, FakeRunner(_behaviour()))
    assert verify(run) is None
    before = _snapshot(project)
    runner = FakeRunner(_behaviour())

    assert verify(start_run(project, repo, runner)) is None

    assert runner.calls == []
    assert _snapshot(project) == before


def test_a_repair_interrupted_by_a_job_failure_finishes_as_one_round(tmp_path: Path) -> None:
    def fail(call: Call) -> AgentResult:
        (call.cwd / "half.txt").write_text("half\n")
        return failed("gone", "auth")

    project, repo, run = _built(tmp_path, FakeRunner(_behaviour(broken=True, repair=fail)))
    with pytest.raises(JobFailed, match="failed with error kind auth: gone"):
        verify(run)
    assert phase_repair_passes(project.records(), PHASE) == []
    runner = FakeRunner(_behaviour())

    assert verify(start_run(project, repo, runner)) is None

    assert runner.roles() == ["repair", "review"]
    (done,) = phase_repair_passes(project.records(), PHASE)
    assert (done.round, done.outcome) == (1, "repaired")


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("levels.json", "[]"),
        ("levels.json", "not json"),
        ("levels.json", '{"revision": "abc"}x'),
        ("repair.json", '{"number": 1, "base_revision": "abc", "lanes": []}'),
        ("repair.json", '{"number": 1, "base_revision": "abc", "lanes": ["lane-1"]}'),
        ("repair.json", '{"number": 1, "base_revision": "abc", "lanes": [{"name": "l"}]}'),
    ],
)
def test_a_damaged_state_file_stops_the_run_and_names_itself(
    tmp_path: Path, name: str, content: str
) -> None:
    _, _, run = _built(tmp_path, FakeRunner(_behaviour()))
    (run.progress.directory / name).write_text(content)

    with pytest.raises(JobFailed, match=name):
        verify(run)
