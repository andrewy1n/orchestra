from __future__ import annotations

import time
from pathlib import Path
from threading import Barrier, Event
from types import SimpleNamespace

import pytest
from deliver_run_support import Call, failed
from deliver_support import PHASE

from orchestra.canon.errors import StoreLockError
from orchestra.conductor.agents import AgentResult
from orchestra.stage.deliver import milestone
from orchestra.stage.deliver.phase_gate import Stopped
from orchestra.stage.deliver.routing import NoRunner
from tests.deliver.test_milestone_loop import SECOND, SLUG, MilestonePulls, install_evidence, world
from tests.deliver.test_milestone_parallel import (
    add_phase,
    drive,
    parallel_runner,
    plan_slug,
)
from tests.stage.test_plan_write import reply


def unique_reply(call: Call) -> str:
    slug = plan_slug(call)
    target = "base.txt" if slug == PHASE else "module.py"
    new_test = f"tests/old/test_{slug}.py"
    return (
        reply()
        .replace('"slug": "task"', f'"slug": "{slug}-task"')
        .replace("`module.py`", f"`{target}`")
        .replace('"module.py"', f'"{target}"')
        .replace("`tests/old/test_new.py`", f"`{new_test}`")
        .replace('"tests/old/test_new.py"', f'"{new_test}"')
    )


def test_a_plain_phase_stop_keeps_independent_phases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, origin = world(tmp_path, second=True)
    first = project.resolve("score:phase", PHASE)
    project.supersede(
        first["id"],
        body=(first.get("body") or "").replace("## Provides\n\nnone", "## Provides\n\nAPI"),
    )
    add_phase(project, "dependent", 3, requires=(PHASE,))
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)

    def on_plan(call: Call) -> str | AgentResult | None:
        if plan_slug(call) == PHASE:
            return failed("plan failed")
        return unique_reply(call)

    adapter = parallel_runner(on_plan=on_plan)
    result = drive(repo, client, adapter)
    assert result.result == "stopped"
    assert result.reason == "plan-job-failed"
    assert result.phase == PHASE
    assert (milestone.directory(repo, SLUG) / "run.log").read_text().count("dependent: plan") == 0
    assert [stop["reason"] for stop in result.stops] == ["plan-job-failed"]
    assert len(client.commits) >= 1


@pytest.mark.parametrize(
    ("reason", "error"),
    [
        ("store-failure", StoreLockError("replica unavailable")),
        ("no-quota", NoRunner("no runner")),
        (
            "post-merge-failed",
            Stopped("post-merge-failed", PHASE, "open post-merge finding"),
        ),
    ],
)
def test_a_shared_cause_stops_an_active_phase(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    reason: str,
    error: BaseException,
) -> None:
    _, repo, origin = world(tmp_path, second=True)
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    entered = Event()
    other_stopped = Event()

    def fake_deliver(
        workspace: object,
        repo_path: Path,
        phase: str,
        **kwargs: object,
    ) -> object:
        sleep = kwargs["sleep"]
        assert callable(sleep)
        if phase == PHASE:
            assert entered.wait(5)
            raise error
        entered.set()
        try:
            sleep(60)
        finally:
            other_stopped.set()
        raise AssertionError("sleep should end on the stop")

    adapter = parallel_runner(on_plan=unique_reply)
    monkeypatch.setattr(milestone.deliver, "deliver", fake_deliver)
    result = drive(
        repo,
        client,
        adapter,
        parallel=2,
        clock=time.time,
        sleep=time.sleep,
    )
    assert result.result == "stopped", result
    assert result.reason == reason, result
    assert other_stopped.wait(5)
    assert next(stop["reason"] for stop in result.stops) == reason
    assert any(stop["reason"] == "queue-stopped" for stop in result.stops)
    assert len(client.pulls) == 0


def test_the_second_environment_failure_stops_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, origin = world(tmp_path, second=True)
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    barrier = Barrier(2)

    def fake_deliver(
        workspace: object,
        repo_path: Path,
        phase: str,
        **kwargs: object,
    ) -> object:
        barrier.wait(5)
        raise Stopped("phase-failed", phase, "environment failed")

    monkeypatch.setattr(milestone.deliver, "deliver", fake_deliver)
    monkeypatch.setattr(
        milestone,
        "environment_failure_signature",
        lambda *args: ["environment", "same"],
    )
    adapter = parallel_runner(on_plan=unique_reply)
    result = drive(repo, client, adapter, parallel=2, clock=time.time, sleep=time.sleep)
    assert (result.result, result.reason) == ("stopped", "environment-failure")
    assert any(stop["reason"] == "environment-failure" for stop in result.stops)
    assert any(stop["reason"] == "phase-failed" for stop in result.stops)


def test_the_run_waits_at_most_the_shutdown_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, origin = world(tmp_path, second=True, config="\n[queue]\nshutdown_timeout_s = 1\n")
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    entered = Event()
    release = Event()
    finished = Event()
    tick = 0.0

    def monotonic() -> float:
        nonlocal tick
        tick += 0.5
        return tick

    monkeypatch.setattr(
        milestone,
        "time",
        SimpleNamespace(monotonic=monotonic, sleep=time.sleep),
    )

    def fake_deliver(
        workspace: object,
        repo_path: Path,
        phase: str,
        **kwargs: object,
    ) -> object:
        if phase == PHASE:
            assert entered.wait(5)
            raise StoreLockError("replica unavailable")
        entered.set()
        release.wait(5)
        finished.set()
        return None

    monkeypatch.setattr(milestone.deliver, "deliver", fake_deliver)
    adapter = parallel_runner(on_plan=unique_reply)
    try:
        result = drive(
            repo,
            client,
            adapter,
            parallel=2,
            clock=time.time,
            sleep=time.sleep,
        )
        assert not finished.is_set()
    finally:
        release.set()
    assert result.result == "stopped"
    assert result.reason == "store-failure"


def test_an_unexpected_phase_exception_stops_the_other_phase_and_raises(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, origin = world(tmp_path, second=True)
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    entered = Event()
    other_stopped = Event()

    class Boom(BaseException):
        pass

    def fake_deliver(
        workspace: object,
        repo_path: Path,
        phase: str,
        **kwargs: object,
    ) -> object:
        sleep = kwargs["sleep"]
        assert callable(sleep)
        if phase == PHASE:
            assert entered.wait(5)
            raise Boom("unexpected")
        entered.set()
        try:
            sleep(60)
        finally:
            other_stopped.set()
        return None

    monkeypatch.setattr(milestone.deliver, "deliver", fake_deliver)
    adapter = parallel_runner(on_plan=unique_reply)
    with pytest.raises(Boom):
        drive(repo, client, adapter, parallel=2, clock=time.time, sleep=time.sleep)
    assert other_stopped.wait(5)


def test_stop_time_lets_active_phases_finish_and_holds_new_phases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, origin = world(tmp_path, second=True)
    first = project.resolve("score:phase", PHASE)
    project.supersede(
        first["id"],
        body=(first.get("body") or "").replace("base: main", "base: milestone/launch"),
    )
    from deliver_support import git

    git(repo, "branch", "phase/ph", "main")
    git(repo, "push", "-q", "origin", "main:refs/heads/milestone/launch")
    git(repo, "branch", "milestone/launch", "main")
    second = project.resolve("score:phase", SECOND)
    project.supersede(
        second["id"],
        body=(second.get("body") or "").replace(
            "## Requires\n\nnone", f"## Requires\n\n- `{PHASE}`: API"
        ),
    )
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    may_start = Event()
    may_start.set()

    def on_plan(call: Call) -> str:
        may_start.clear()
        return unique_reply(call)

    adapter = parallel_runner(on_plan=on_plan)
    result = drive(
        repo,
        client,
        adapter,
        parallel=2,
        may_start_phase=may_start.is_set,
        clock=time.time,
        sleep=time.sleep,
    )
    assert (result.result, result.reason) == ("stopped", "stop-time")
    assert len(client.pulls) >= 1
    run_log = (milestone.directory(repo, SLUG) / "run.log").read_text()
    assert f"{SECOND}: plan" not in run_log
