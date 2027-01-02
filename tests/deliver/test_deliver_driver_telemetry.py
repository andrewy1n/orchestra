"""Driver telemetry for a headless deliver run."""

from __future__ import annotations

import io
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from threading import Event

import pytest
from deliver_run_support import (
    PHASE_CHECKS,
    REVIEW_PASS,
    Call,
    FakeClock,
    FakeRunner,
    failed,
    start_run,
    write_tasks,
)
from deliver_support import PHASE, git, make_world
from test_deliver_build_loop import _world as build_world
from test_deliver_faults import _agents, _faulty, _pause
from test_deliver_faults import _world as fault_world
from test_deliver_finish import CONFIG, Delivered, _behave, _fail_once

from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents import AgentResult
from orchestra.conductor.agents.ledger import JobEnd, JobStart, Ledger, ledger_path
from orchestra.conductor.agents.telemetry import (
    JobEndEntry,
    JobStartEntry,
    RunFlags,
    RunState,
    RunStatus,
    RunTime,
    TelemetryError,
    append_run_time,
    read_events,
    read_jobs,
    read_run_state,
    read_run_times,
    run_state_path,
    run_times_path,
    write_run_state,
)
from orchestra.stage.deliver import deliver
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.context import JobFailed
from orchestra.stage.deliver.guard import UnsafeJob
from orchestra.stage.deliver.progress import Progress
from orchestra.stage.deliver.routing import NO_FLAGS, Claim, JobRoute, NoRunner, RunnerFlags
from orchestra.stage.deliver.verify_loop import verify
from orchestra.views.cli import architecture_context, render_brief
from orchestra.views.read.deliver import phase_deliver_view


def _iso(value: float) -> str:
    return datetime.fromtimestamp(value, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _bare(name: str | None, suffix: str) -> None:
    assert name is not None
    assert "/" not in name and "\\" not in name and ".." not in name
    assert name.endswith(suffix)


def _run(
    repo: Path,
    runner: FakeRunner,
    *,
    flags: RunnerFlags = NO_FLAGS,
    stream: io.StringIO | None = None,
) -> Delivered:
    return deliver(
        Workspace.resolve(repo),
        repo,
        PHASE,
        stream=stream or io.StringIO(),
        render_brief=render_brief,
        architecture_context=architecture_context,
        adapter_for=lambda spec: runner,
        flags=flags,
        cwd=repo,
    )


def test_a_run_records_pid_flags_and_moves_through_the_stages(tmp_path: Path) -> None:
    project, repo = fault_world(tmp_path, _agents())
    flags = RunnerFlags(prefer=("one",), exclude=("two",))
    run = start_run(project, repo, FakeRunner(), flags=flags)

    opened = read_run_state(repo, PHASE)
    assert opened is not None
    assert opened.pid == os.getpid()
    assert opened.status == "running"
    assert opened.stage == "start"
    assert opened.flags == RunFlags(prefer=("one",), exclude=("two",))

    assert build(run) is None

    building = read_run_state(repo, PHASE)
    assert building is not None
    assert building.status == "running"
    assert building.stage == "build"
    assert building.waiting_until is None


def _dead_pid() -> int:
    pid = 1 << 30
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return pid
    except PermissionError:
        pass
    raise AssertionError("expected a pid that is not running")


def test_a_finished_run_appends_one_run_time_line(tmp_path: Path) -> None:
    _, repo = make_world(tmp_path, config=CONFIG)

    assert _run(repo, FakeRunner(_behave)) == Delivered("", False)

    times = read_run_times(repo, PHASE)
    state = read_run_state(repo, PHASE)
    assert state is not None
    assert len(times) == 1
    assert times[0].started_at == state.started_at
    assert times[0].ended_at == state.updated_at


def test_a_blocked_run_and_a_failed_run_each_append_one_run_time_line(tmp_path: Path) -> None:
    _, blocked_repo = make_world(tmp_path / "blocked", config=CONFIG)

    def blocked(call: Call) -> str | AgentResult | None:
        if call.role == "build":
            return "BLOCKED a: R1 is impossible"
        return _behave(call)

    _run(blocked_repo, FakeRunner(blocked))
    assert len(read_run_times(blocked_repo, PHASE)) == 1

    _, failed_repo = make_world(tmp_path / "failed", config=CONFIG)

    def explode(call: Call) -> str | AgentResult | None:
        raise RuntimeError("adapter failed")

    with pytest.raises(RuntimeError, match="adapter failed"):
        _run(failed_repo, FakeRunner(explode))
    assert len(read_run_times(failed_repo, PHASE)) == 1


def test_opening_after_a_killed_run_appends_the_killed_run_first(tmp_path: Path) -> None:
    _, repo = make_world(tmp_path, config=CONFIG)
    started = "2026-12-13T07:00:00Z"
    updated = "2026-12-13T07:05:00Z"
    write_run_state(
        repo,
        RunState(
            pid=_dead_pid(),
            phase=PHASE,
            status="running",
            stage="build",
            started_at=started,
            updated_at=updated,
            flags=RunFlags(),
        ),
    )
    progress = Progress(
        repo / ".git" / "orchestra" / "deliver" / PHASE,
        io.StringIO(),
        repo=repo,
        phase=PHASE,
    )

    progress.open_run(RunFlags())

    times = read_run_times(repo, PHASE)
    assert len(times) == 1
    assert times[0].started_at == started
    assert times[0].ended_at == updated
    progress.finish_run("done")
    assert len(read_run_times(repo, PHASE)) == 2


@pytest.mark.parametrize("status", ["done", "blocked", "failed"])
def test_opening_after_a_terminal_run_appends_its_missing_time(
    tmp_path: Path, status: RunStatus
) -> None:
    _, repo = make_world(tmp_path, config=CONFIG)
    started = "2026-12-13T07:00:00Z"
    updated = "2026-12-13T07:05:00Z"
    write_run_state(
        repo,
        RunState(
            pid=_dead_pid(),
            phase=PHASE,
            status=status,
            stage="finish",
            started_at=started,
            updated_at=updated,
            flags=RunFlags(),
        ),
    )
    progress = Progress(
        repo / ".git" / "orchestra" / "deliver" / PHASE,
        io.StringIO(),
        repo=repo,
        phase=PHASE,
    )

    progress.open_run(RunFlags())

    assert read_run_times(repo, PHASE) == [RunTime(started_at=started, ended_at=updated)]
    progress.finish_run("done")
    assert len(read_run_times(repo, PHASE)) == 2


def test_opening_after_a_crashed_run_does_not_append_its_time_twice(tmp_path: Path) -> None:
    _, repo = make_world(tmp_path, config=CONFIG)
    started = "2026-12-13T07:00:00Z"
    updated = "2026-12-13T07:05:00Z"
    interval = RunTime(started_at=started, ended_at=updated)
    write_run_state(
        repo,
        RunState(
            pid=_dead_pid(),
            phase=PHASE,
            status="running",
            stage="build",
            started_at=started,
            updated_at=updated,
            flags=RunFlags(),
        ),
    )
    append_run_time(repo, PHASE, interval)
    progress = Progress(
        repo / ".git" / "orchestra" / "deliver" / PHASE,
        io.StringIO(),
        repo=repo,
        phase=PHASE,
    )

    progress.open_run(RunFlags())

    assert read_run_times(repo, PHASE) == [interval]
    progress.finish_run("done")
    times = read_run_times(repo, PHASE)
    assert len(times) == 2
    assert times[0] == interval


def test_runs_with_the_same_timestamps_each_append_a_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo = make_world(tmp_path, config=CONFIG)
    stamp = "2026-12-13T07:00:00Z"
    monkeypatch.setattr("orchestra.stage.deliver.progress.now_text", lambda: stamp)
    for _ in range(2):
        progress = Progress(
            repo / ".git" / "orchestra" / "deliver" / PHASE,
            io.StringIO(),
            repo=repo,
            phase=PHASE,
        )
        progress.open_run(RunFlags())
        progress.finish_run("done")

    times = read_run_times(repo, PHASE)
    assert [(item.started_at, item.ended_at) for item in times] == [
        (stamp, stamp),
        (stamp, stamp),
    ]


def test_opening_after_a_terminal_run_with_the_same_timestamp_appends_its_line(
    tmp_path: Path,
) -> None:
    _, repo = make_world(tmp_path, config=CONFIG)
    stamp = "2026-12-13T07:00:00Z"
    append_run_time(repo, PHASE, RunTime(started_at=stamp, ended_at=stamp, run_id="first"))
    write_run_state(
        repo,
        RunState(
            pid=_dead_pid(),
            phase=PHASE,
            status="done",
            stage="finish",
            started_at=stamp,
            updated_at=stamp,
            flags=RunFlags(),
            run_id="second",
        ),
    )
    progress = Progress(
        repo / ".git" / "orchestra" / "deliver" / PHASE,
        io.StringIO(),
        repo=repo,
        phase=PHASE,
    )

    progress.open_run(RunFlags())

    times = read_run_times(repo, PHASE)
    assert [(item.started_at, item.ended_at, item.run_id) for item in times] == [
        (stamp, stamp, "first"),
        (stamp, stamp, "second"),
    ]


def test_opening_after_a_recorded_terminal_run_with_a_later_update_keeps_one_line(
    tmp_path: Path,
) -> None:
    _, repo = make_world(tmp_path, config=CONFIG)
    started = "2026-12-13T07:00:00Z"
    ended = "2026-12-13T07:05:00Z"
    updated = "2026-12-13T07:06:00Z"
    write_run_state(
        repo,
        RunState(
            pid=_dead_pid(),
            phase=PHASE,
            status="done",
            stage="finish",
            started_at=started,
            updated_at=updated,
            flags=RunFlags(),
        ),
    )
    append_run_time(repo, PHASE, RunTime(started_at=started, ended_at=ended))
    progress = Progress(
        repo / ".git" / "orchestra" / "deliver" / PHASE,
        io.StringIO(),
        repo=repo,
        phase=PHASE,
    )

    progress.open_run(RunFlags())

    assert read_run_times(repo, PHASE) == [RunTime(started_at=started, ended_at=ended)]


def test_restart_after_a_crashed_run_reports_a_malformed_run_time_log(tmp_path: Path) -> None:
    _, repo = make_world(tmp_path, config=CONFIG)
    write_run_state(
        repo,
        RunState(
            pid=_dead_pid(),
            phase=PHASE,
            status="running",
            stage="build",
            started_at="2026-12-13T07:00:00Z",
            updated_at="2026-12-13T07:05:00Z",
            flags=RunFlags(),
        ),
    )
    path = run_times_path(repo, PHASE)
    path.write_text("{broken\n", encoding="utf-8")

    with pytest.raises(TelemetryError, match=r"run-times\.jsonl:1") as raised:
        _run(repo, FakeRunner(_behave))

    assert str(path) in str(raised.value)
    assert "run is not open" not in str(raised.value)
    state = read_run_state(repo, PHASE)
    assert state is not None and state.status == "stopped"


def test_deliver_run_writes_the_log_the_events_and_tagged_job_starts(tmp_path: Path) -> None:
    _, repo = make_world(tmp_path, config=CONFIG)
    seen: list[tuple[str, str]] = []

    def behave(call: Call) -> str | AgentResult | None:
        state = read_run_state(repo, PHASE)
        assert state is not None and state.status == "running"
        seen.append((call.role, state.stage))
        return _behave(call)

    stream = io.StringIO()
    runner = FakeRunner(behave)
    delivered = _run(repo, runner, flags=RunnerFlags(prefer=("claude-cli",)), stream=stream)

    assert delivered == Delivered("", False)
    assert seen == [("build", "build"), ("review", "verify"), ("outcome", "finish")]
    assert "wave 1: started a" in stream.getvalue()
    log = (repo / ".git" / "orchestra" / "deliver" / PHASE / "run.log").read_text()
    assert "wave 1: started a" in log
    assert "landing a Ready pull request" in log
    finished = read_run_state(repo, PHASE)
    assert finished is not None
    assert finished.status == "done"
    assert finished.stage == "finish"
    assert finished.pid == os.getpid()
    assert finished.flags == RunFlags(prefer=("claude-cli",))
    assert finished.blocker is None
    assert finished.waiting_until is None
    events = read_events(repo, PHASE)
    kinds = {event.kind for event in events}
    assert {"WAVE", "ROUTING", "JOB", "VERIFY"} <= kinds
    assert "BLOCKED" not in kinds
    wave = next(event for event in events if event.kind == "WAVE")
    assert wave.fields["tasks"] == ["a"]
    assert wave.stats["tasks"] == 1
    starts = [line for line in Ledger(ledger_path(repo)).lines() if isinstance(line, JobStart)]
    assert (PHASE, "build", "a") in {(line.phase, line.role, line.task) for line in starts}
    assert all(line.phase == PHASE for line in starts)
    jobs = read_jobs(repo, PHASE)
    opened_jobs = [job for job in jobs if isinstance(job, JobStartEntry)]
    closed_jobs = [job for job in jobs if isinstance(job, JobEndEntry)]
    assert opened_jobs and len(opened_jobs) == len(closed_jobs)
    for started, ended in zip(opened_jobs, closed_jobs, strict=True):
        assert started.job_id == ended.job_id
        _bare(started.prompt_file, ".md")
        _bare(started.transcript_file, ".transcript")
        assert started.prompt_file == ended.prompt_file
        assert started.transcript_file == ended.transcript_file
    ended_events = [
        event for event in events if event.kind == "JOB" and event.fields.get("point") == "end"
    ]
    assert ended_events
    assert all(event.stats.get("tokens_total") == 10 for event in ended_events)
    view = phase_deliver_view(repo, PHASE)
    assert sum(group.tokens_total for group in view.event_groups) == 10 * len(ended_events)


def test_a_runner_fault_emits_a_fault_and_retries_on_the_next_runner(tmp_path: Path) -> None:
    project, repo = fault_world(tmp_path, _agents())
    run = start_run(project, repo, _faulty("crash", "one"))

    assert build(run) is None

    faults = [event for event in read_events(repo, PHASE) if event.kind == "FAULT"]
    assert [(event.issue, event.excerpt, event.fields["runner"]) for event in faults] == [
        ("crash", "fault", "one")
    ]
    assert [event.owner for event in faults] == ["runner"]
    assert "fault crash" in (run.progress.directory / "run.log").read_text()
    jobs = read_jobs(repo, PHASE)
    assert [type(job) for job in jobs] == [JobStartEntry, JobEndEntry, JobStartEntry, JobEndEntry]
    first, _, second, _ = jobs
    assert isinstance(first, JobStartEntry) and isinstance(second, JobStartEntry)
    _bare(first.transcript_file, ".transcript")
    assert first.transcript_file is not None and ".2." not in first.transcript_file
    _bare(second.transcript_file, ".2.transcript")
    assert first.prompt_file == second.prompt_file
    starts = [line for line in Ledger(ledger_path(repo)).lines() if isinstance(line, JobStart)]
    assert [(line.phase, line.role, line.task) for line in starts] == [
        (PHASE, "build", "a"),
        (PHASE, "build", "a"),
    ]


def test_a_land_refusal_records_the_refusal_and_the_tier_move(tmp_path: Path) -> None:
    project, repo = fault_world(tmp_path, _agents())

    def stays_broken(call: Call) -> None:
        for root in call.tasks.values():
            with (root / "BROKEN").open("a", encoding="utf-8") as handle:
                handle.write("x\n")

    assert build(start_run(project, repo, FakeRunner(stays_broken))) is not None

    events = read_events(repo, PHASE)
    refused = [event for event in events if event.kind == "REFUSED"]
    assert refused
    assert all(event.owner == "code" for event in refused)
    assert refused[0].issue == "refused"
    assert refused[0].excerpt
    assert any(
        isinstance(moves := event.fields.get("tier_moves"), list)
        and "light -> heavy: task land refused a 2 times" in moves
        for event in events
        if event.kind == "ROUTING"
    )


def test_a_merge_conflict_emits_merge_events(tmp_path: Path) -> None:
    project, repo = build_world(tmp_path, {"a": "subagent", "b": "subagent"})

    def behave(call: Call) -> None:
        if call.role == "resolve":
            (call.cwd / "base.txt").write_text("a and b\n")
            return
        for task, root in call.tasks.items():
            (root / "base.txt").write_text(f"{task}\n")

    assert build(start_run(project, repo, FakeRunner(behave))) is None

    merges = [event for event in read_events(repo, PHASE) if event.kind == "MERGE"]
    conflicts = [event for event in merges if event.fields.get("files")]
    assert len(conflicts) == 1
    conflict = conflicts[0].fields
    assert conflict["files"] == ["base.txt"]
    task = conflict["task"]
    assert isinstance(task, str)
    assert any(
        event.fields.get("resolved") is True and event.fields.get("task") == task
        for event in merges
    )
    merged = [
        name
        for event in merges
        if isinstance(names := event.fields.get("merged"), list)
        for name in names
    ]
    assert set(merged) == {"a", "b"} - {task}


def test_verify_and_repair_emit_events(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, config=PHASE_CHECKS)

    def behave(call: Call) -> str | None:
        if call.role == "repair":
            state = read_run_state(repo, PHASE)
            assert state is not None and state.stage == "repair"
            (call.cwd / "BROKEN").unlink()
            return None
        if call.role == "review":
            state = read_run_state(repo, PHASE)
            assert state is not None and state.stage == "verify"
            return REVIEW_PASS
        write_tasks(call)
        return None

    run = start_run(project, repo, FakeRunner(behave))
    assert build(run) is None
    tree = run.ready.place.worktree
    (tree / "BROKEN").write_text("x\n")
    git(tree, "add", "BROKEN")
    git(tree, "commit", "-qm", "break the check")

    assert verify(run) is None

    events = read_events(repo, PHASE)
    checks = [event for event in events if event.kind == "VERIFY" and event.group == "phase-verify"]
    assert [event.fields["blocked"] for event in checks] == [True, False]
    assert checks[0].excerpt
    repairs = [event for event in events if event.kind == "REPAIR"]
    assert any(
        isinstance(event.fields.get("lanes"), list) and event.fields["lanes"] for event in repairs
    )
    assert any(event.fields.get("outcome") == "repaired" for event in repairs)
    state = read_run_state(repo, PHASE)
    assert state is not None and state.stage == "verify"


def test_a_quota_wait_records_waiting_and_clears_it(tmp_path: Path) -> None:
    config = _agents(("one",), settings="quota_wait_max_s = 100\ncooldown_s = 100\n")
    project, repo = fault_world(tmp_path, config)
    seen: list[RunState] = []

    class Watch(FakeClock):
        def sleep(self, seconds: float) -> None:
            state = read_run_state(repo, PHASE)
            assert state is not None
            seen.append(state)
            assert state.waiting_until == _iso(self.now + seconds)
            super().sleep(seconds)

    clock = Watch()
    _pause(repo, clock, "one")

    assert build(start_run(project, repo, FakeRunner(), clock=clock)) is None

    assert len(seen) == 1
    assert seen[0].status == "waiting"
    assert seen[0].waiting_reason == "quota"
    assert seen[0].stage == "build"
    finished = read_run_state(repo, PHASE)
    assert finished is not None
    assert finished.status == "running"
    assert finished.waiting_until is None
    assert finished.waiting_reason is None
    assert "waiting_until" not in json.loads(
        run_state_path(repo, PHASE).read_text(encoding="utf-8")
    )
    waits = [event for event in read_events(repo, PHASE) if event.kind == "WAIT"]
    assert len(waits) == 1
    assert waits[0].issue == "quota"
    assert waits[0].fields["tier"] == "light"
    assert waits[0].fields["wait_s"] in (100, 100.0)
    assert (
        "waiting 100s" in (repo / ".git" / "orchestra" / "deliver" / PHASE / "run.log").read_text()
    )


def test_one_quota_wait_ending_keeps_the_other_wait_visible(tmp_path: Path) -> None:
    config = _agents(("one",), settings="quota_wait_max_s = 100\ncooldown_s = 100\n")
    project, repo = fault_world(tmp_path, config)
    entered = (Event(), Event())
    release = (Event(), Event())

    class Watch(FakeClock):
        def sleep(self, seconds: float) -> None:
            index = int(entered[0].is_set())
            entered[index].set()
            assert release[index].wait(timeout=10)

    clock = Watch()
    _pause(repo, clock, "one")
    run = start_run(project, repo, FakeRunner(), clock=clock, flags=RunnerFlags(runner="one"))

    def claim(task: str) -> Claim | NoRunner:
        return run.router.claim(
            run.role_route("repair"), (), run.progress.event, phase=PHASE, role="repair", task=task
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            first = pool.submit(claim, "first")
            assert entered[0].wait(timeout=10)
            second = pool.submit(claim, "second")
            assert entered[1].wait(timeout=10)
            clock.now += 100
            release[0].set()
            assert isinstance(first.result(timeout=10), Claim)
            waiting = read_run_state(repo, PHASE)
            assert waiting is not None and waiting.status == "waiting"
            assert waiting.waiting_until == _iso(clock.now)
        finally:
            for ready in release:
                ready.set()
        second.result(timeout=10)
    state = read_run_state(repo, PHASE)
    assert state is not None and state.status == "running"
    assert state.waiting_until is None and state.waiting_reason is None


@pytest.mark.parametrize("error", [RuntimeError("adapter failed"), KeyboardInterrupt()])
def test_adapter_exceptions_close_the_job_and_run(tmp_path: Path, error: BaseException) -> None:
    _, repo = make_world(tmp_path, config=CONFIG)

    def explode(call: Call) -> None:
        (job,) = read_jobs(repo, PHASE)
        assert isinstance(job, JobStartEntry)
        raise error

    with pytest.raises(type(error)):
        _run(repo, FakeRunner(explode))

    start, end = read_jobs(repo, PHASE)
    assert isinstance(start, JobStartEntry) and isinstance(end, JobEndEntry)
    assert end.job_id == start.job_id
    assert end.transcript_file == start.transcript_file
    assert end.status == "error"
    ledger = Ledger(ledger_path(repo)).lines()
    assert isinstance(ledger[0], JobStart) and ledger[0].job == end.job_id
    faults = [event for event in read_events(repo, PHASE) if event.kind == "FAULT"]
    _, ledger_end = ledger
    assert isinstance(ledger_end, JobEnd) and ledger_end.job == end.job_id
    if isinstance(error, KeyboardInterrupt):
        assert end.error_kind == "none"
        assert ledger_end.error_kind == "none"
        assert not faults
    else:
        assert end.error_kind == "crash"
        assert ledger_end.error_kind == "crash"
        (fault,) = faults
        assert fault.issue == "crash"
        assert type(error).__name__ in (fault.excerpt or "")
    state = read_run_state(repo, PHASE)
    assert state is not None and state.status == "failed"
    assert type(error).__name__ in (state.blocker or "")


def test_a_blocker_finishes_blocked_and_a_gate_blocker_is_an_event(tmp_path: Path) -> None:
    _, repo = make_world(tmp_path, config=CONFIG)

    def blocked(call: Call) -> str | AgentResult | None:
        if call.role == "build":
            return "BLOCKED a: R1 is impossible"
        return _behave(call)

    delivered = _run(repo, FakeRunner(blocked))

    assert delivered.draft
    assert delivered.blocker == "task a: unspecified: R1 is impossible"
    state = read_run_state(repo, PHASE)
    assert state is not None
    assert state.status == "blocked"
    assert state.blocker == delivered.blocker
    assert state.stage == "finish"
    blocked_events = [event for event in read_events(repo, PHASE) if event.kind == "BLOCKED"]
    assert len(blocked_events) == 1
    assert blocked_events[0].excerpt == "task a: unspecified: R1 is impossible"
    assert (
        "landing a Draft pull request"
        in (repo / ".git" / "orchestra" / "deliver" / PHASE / "run.log").read_text()
    )

    _, gated = make_world(
        tmp_path / "gate", config=CONFIG.replace('["clean", "review"]', '["clean"]')
    )
    gate = _run(gated, FakeRunner(_behave))
    assert gate.draft
    assert "missing reviewer-pass-at-head" in gate.blocker
    gate_events = [event for event in read_events(gated, PHASE) if event.kind == "BLOCKED"]
    assert any("missing reviewer-pass-at-head" in (event.excerpt or "") for event in gate_events)
    gate_state = read_run_state(gated, PHASE)
    assert gate_state is not None and gate_state.status == "blocked"
    assert gate_state.blocker == gate.blocker


def test_a_failed_run_can_be_resumed_and_an_unsafe_job_still_aborts(tmp_path: Path) -> None:
    _, repo = make_world(tmp_path / "resume", config=CONFIG)
    runner = FakeRunner(_fail_once("review"))

    with pytest.raises(JobFailed):
        _run(repo, runner)

    failed_state = read_run_state(repo, PHASE)
    assert failed_state is not None
    assert failed_state.status == "failed"
    assert failed_state.blocker is not None
    assert "JobFailed" in failed_state.blocker
    assert "killed" in failed_state.blocker
    assert any(
        event.kind == "FAULT" and event.excerpt == "killed" for event in read_events(repo, PHASE)
    )

    assert _run(repo, runner) == Delivered("", False)
    resumed = read_run_state(repo, PHASE)
    assert resumed is not None and resumed.status == "done"
    assert any(event.kind == "FAULT" for event in read_events(repo, PHASE))

    project, unsafe_repo = fault_world(tmp_path / "unsafe", _agents())

    def move_head(call: Call) -> AgentResult:
        git(call.cwd, "commit", "-q", "--allow-empty", "-m", "moved")
        return failed("fault")

    with pytest.raises(UnsafeJob):
        _run(unsafe_repo, FakeRunner(move_head))

    unsafe_state = read_run_state(unsafe_repo, PHASE)
    assert unsafe_state is not None
    assert unsafe_state.status == "failed"
    assert unsafe_state.blocker is not None and unsafe_state.blocker.startswith("UnsafeJob:")
    assert project.resolve("score:phase", PHASE)["lifecycle_state"] in {"planned", "in_progress"}


def test_update_run_before_open_is_rejected(tmp_path: Path) -> None:
    progress = Progress(tmp_path / "logs", io.StringIO(), repo=tmp_path, phase=PHASE)
    with pytest.raises(TelemetryError, match="run is not open"):
        progress.update_run(stage="build")


def test_a_shared_batch_logs_its_members_and_counts_cost_once(tmp_path: Path) -> None:
    project, repo = build_world(tmp_path, {"a": "inline", "b": "inline"})
    live: list[tuple[str, ...]] = []

    def behave(call: Call) -> None:
        view = phase_deliver_view(repo, PHASE, tasks=project.records())
        live.extend(a.members for a in view.task_attempts if a.running)
        write_tasks(call)

    assert build(start_run(project, repo, FakeRunner(behave))) is None

    assert live == [("a", "b")]
    records = project.records()
    view = phase_deliver_view(repo, PHASE, tasks=records, reports=records)
    (attempt,) = view.task_attempts
    assert attempt.role == "batch"
    assert attempt.members == ("a", "b")
    assert attempt.job_id is not None
    assert view.totals.tokens_total == attempt.tokens_total
    assert view.totals.cost_usd == (attempt.cost_usd or 0.0)
    job_events = [event for event in read_events(repo, PHASE) if event.kind == "JOB"]
    assert [event.fields.get("point") for event in job_events] == ["start", "end"]
    assert [event.fields.get("members") for event in job_events] == [["a", "b"], ["a", "b"]]
    assert all(event.fields.get("job_id") == attempt.job_id for event in job_events)


def test_a_batch_wait_and_denial_name_members_before_a_runner_is_claimed(tmp_path: Path) -> None:
    config = _agents(("one",), settings="quota_wait_max_s = 100\ncooldown_s = 100\n")
    project, repo = fault_world(tmp_path, config)
    clock = FakeClock()
    _pause(repo, clock, "one")
    run = start_run(project, repo, FakeRunner(), clock=clock)

    claim = run.router.claim(
        JobRoute("light"),
        (),
        run.progress.event,
        phase=PHASE,
        role="batch",
        task="a+1",
        members=("a", "b"),
    )

    assert isinstance(claim, Claim)
    waits = [event for event in read_events(repo, PHASE) if event.kind == "WAIT"]
    assert len(waits) == 1
    assert waits[0].scope == "a+1"
    assert waits[0].fields["members"] == ["a", "b"]
    assert "job_id" not in waits[0].fields

    denied_project, denied_repo = fault_world(
        tmp_path / "denied", _agents(settings="quota_wait_max_s = 0\n")
    )
    denied_clock = FakeClock()
    _pause(denied_repo, denied_clock, "one", "two", "three")
    denied = start_run(denied_project, denied_repo, FakeRunner(), clock=denied_clock)
    refused = denied.router.claim(
        JobRoute("light"),
        (),
        denied.progress.event,
        phase=PHASE,
        role="batch",
        task="c+1",
        members=("c", "d"),
    )
    assert isinstance(refused, NoRunner)

    denied_routes = [
        event
        for event in read_events(denied_repo, PHASE)
        if event.kind == "ROUTING" and event.issue == "no-runner"
    ]
    assert len(denied_routes) == 1
    assert denied_routes[0].scope == "c+1"
    assert denied_routes[0].fields["members"] == ["c", "d"]
    assert "job_id" not in denied_routes[0].fields


def test_a_batch_fault_records_the_job_and_its_members(tmp_path: Path) -> None:
    project, repo = fault_world(tmp_path, _agents())
    run = start_run(project, repo, _faulty("crash", "one"))

    result = run.job(
        "batch",
        "a+1",
        "prompt",
        run.ready.place.worktree,
        route=JobRoute("light"),
        members=("a", "b"),
    )

    assert result.error_kind == "none"
    faults = [event for event in read_events(repo, PHASE) if event.kind == "FAULT"]
    (fault,) = faults
    assert fault.fields["members"] == ["a", "b"]
    ends = [job for job in read_jobs(repo, PHASE) if isinstance(job, JobEndEntry)]
    assert fault.fields["job_id"] == ends[0].job_id
    assert ends[0].members == ("a", "b")
    assert ends[1].members == ("a", "b")


def test_a_batch_claim_without_members_is_refused(tmp_path: Path) -> None:
    project, repo = fault_world(tmp_path, _agents(("one",)))
    run = start_run(project, repo, FakeRunner(), clock=FakeClock())

    with pytest.raises(ValueError, match="needs members"):
        run.router.claim(
            JobRoute("light"), (), run.progress.event, phase=PHASE, role="batch", task="a+1"
        )
