"""Deliver read models: liveness, grouping, cost, pools, canon fallback, and log tails."""

from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.agents.ledger import Ledger, ledger_path
from orchestra.conductor.agents.telemetry import (
    DeliverEvent,
    JobEndEntry,
    JobStartEntry,
    RunState,
    RunStatus,
    TelemetryError,
    append_event,
    append_job,
    jobs_path,
    phase_deliver_dir,
    run_state_path,
    write_run_state,
)
from orchestra.views.read.deliver import (
    DeliverTotals,
    EventGroup,
    RoleCost,
    RunnerPoolsView,
    RunnerStatus,
    TaskAttempt,
    TierPool,
    TranscriptTail,
    deliver_fingerprint,
    phase_deliver_view,
    read_deliver_transcript,
)

PHASE = "observability"
STARTED = "2026-12-13T07:00:00Z"
UPDATED = "2026-12-13T07:01:30Z"
NOW = 1_000.0
CONFIG = """\
[verify.unit]
runner = ["pytest", "{tests}", "--junitxml={report}"]
"""
AGENTS = """\
[verify.unit]
runner = ["pytest", "{tests}", "--junitxml={report}"]

[agents]
tier_order = ["light", "heavy"]
pause_after_faults = 3
cooldown_s = 900

[agents.runners.paused]
adapter = "claude-cli"

[agents.runners.warming]
adapter = "claude-cli"

[agents.runners.limited]
adapter = "claude-cli"
quota = { window = "100s", max_jobs = 1 }

[agents.runners.busy]
adapter = "claude-cli"
quota = { window = "100s", max_jobs = 1 }

[agents.tiers.light]
pool = ["paused", "warming", "limited"]
policy = "least-used"

[agents.tiers.heavy]
pool = ["busy"]
policy = "preference"

[agents.sizes]
XS = "light"
S = "light"
M = "light"
L = "heavy"
XL = "heavy"

[agents.roles]
repair = "light"
review = "heavy"
"""


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def _repo(tmp_path: Path, config: str = CONFIG) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q")
    _git(
        root,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@t",
        "commit",
        "-qm",
        "init",
        "--allow-empty",
    )
    (root / "orchestra.toml").write_text(config)
    return root


def _state(
    *,
    pid: int | None = None,
    status: RunStatus = "running",
    stage: str = "build",
    phase: str = PHASE,
) -> RunState:
    return RunState(
        pid=os.getpid() if pid is None else pid,
        phase=phase,
        status=status,
        stage=stage,
        started_at=STARTED,
        updated_at=UPDATED,
    )


def _dead_pid() -> int:
    pid = 1 << 30
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return pid
    except PermissionError:
        pass
    raise AssertionError("expected a pid that is not running")


def _record(
    record_type: str,
    subject: str,
    payload: JsonObject,
    *,
    state: str = "done",
    recorded_at: str = "2026-12-13T08:00:00Z",
) -> Record:
    record: Record = {
        "id": f"id-{subject}",
        "record_type": record_type,
        "subject": subject,
        "payload": payload,
        "lifecycle_state": state,
        "relationships": {},
        "revision": "rev",
        "recorded_at": recorded_at,
    }
    return record


def _task(subject: str, phase: str = PHASE, *, state: str = "done") -> Record:
    return _record(
        "score:work-item",
        subject,
        {"title": subject, "assignee": "", "effort": "dashboard", "phase": phase},
        state=state,
    )


def _report(
    subject: str,
    *,
    cost: float,
    tokens: int,
    recorded_at: str,
) -> Record:
    return _record(
        "conductor:execution-report",
        f"{subject}-report",
        {
            "work_item": subject,
            "result": "pass",
            "verdict": "pass",
            "revision": "abc",
            "runner": "claude",
            "model": "opus",
            "tokens_total": tokens,
            "cost_usd": cost,
            "job_duration_s": 61.5,
            "pool": ["a", "b"],
            "policy": "preference",
            "dropped": ["codex"],
            "tier_moves": ["light->heavy"],
        },
        state="recorded",
        recorded_at=recorded_at,
    )


def test_a_live_running_pid_stays_running(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    state = _state()
    write_run_state(repo, state)

    assert phase_deliver_view(repo, PHASE).run == state


def test_a_dead_running_pid_is_stopped_and_a_finished_run_stays_done(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    dead = _dead_pid()
    write_run_state(repo, _state(pid=dead, status="running"))

    assert phase_deliver_view(repo, PHASE).run == _state(pid=dead, status="stopped")
    stored = json.loads(run_state_path(repo, PHASE).read_text(encoding="utf-8"))
    assert stored["status"] == "running"

    finished = "finished-phase"
    done = _state(pid=dead, status="done", stage="finish", phase=finished)
    write_run_state(repo, done)

    assert phase_deliver_view(repo, finished).run == done


def test_events_group_into_steps_with_counts_and_cost(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    state = _state(status="done", stage="verify")
    write_run_state(repo, state)
    wave = DeliverEvent(
        at=STARTED,
        group="wave-1",
        scope="alpha",
        kind="WAVE",
        summary="wave started",
        stats={"tasks": 2, "cost_usd": 1.5, "tokens_total": 100},
    )
    job = DeliverEvent(
        at=STARTED,
        group="wave-1",
        scope="alpha",
        kind="JOB",
        summary="alpha finished",
    )
    verify = DeliverEvent(
        at=UPDATED,
        group="phase-verify",
        scope=PHASE,
        kind="VERIFY",
        summary="checks passed",
        stats={"cost_usd": 0.25, "tokens_total": 10},
    )
    wait = DeliverEvent(
        at=UPDATED,
        group="phase-verify",
        scope=PHASE,
        kind="WAIT",
        summary="quota",
        stats={"wait_s": 12},
    )
    repair = DeliverEvent(
        at=UPDATED,
        group="repair r1",
        scope="alpha",
        kind="REPAIR",
        summary="repair started",
    )
    step = DeliverEvent(
        at=STARTED,
        group="build alpha",
        scope="alpha",
        kind="ROUTING",
        summary="routed",
    )
    for event in (wave, job, verify, wait, repair, step):
        append_event(repo, PHASE, event)

    view = phase_deliver_view(repo, PHASE)

    assert view.run == state
    assert view.event_groups == (
        EventGroup(
            group="wave-1",
            step="wave",
            events=(wave, job),
            counts=(("WAVE", 1), ("JOB", 1)),
            cost_usd=1.5,
            tokens_total=100,
        ),
        EventGroup(
            group="phase-verify",
            step="verify",
            events=(verify, wait),
            counts=(("VERIFY", 1), ("WAIT", 1)),
            cost_usd=0.25,
            tokens_total=10,
        ),
        EventGroup(
            group="repair r1",
            step="repair",
            events=(repair,),
            counts=(("REPAIR", 1),),
            cost_usd=0.0,
            tokens_total=0,
        ),
        EventGroup(
            group="build alpha",
            step="step",
            events=(step,),
            counts=(("ROUTING", 1),),
            cost_usd=0.0,
            tokens_total=0,
        ),
    )
    assert view.totals == DeliverTotals(
        cost_usd=0.0,
        tokens_total=0,
        verify_rounds=1,
        elapsed_s=90.0,
        wait_s=12.0,
    )


def test_job_costs_sum_by_role_and_keep_routing_on_each_attempt(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    append_job(
        repo,
        PHASE,
        JobStartEntry(
            job_id="job-1",
            at=STARTED,
            role="build",
            name="alpha",
            runner="haiku",
            model="m1",
            prompt_file="0001-build.md",
            transcript_file="0001-build.transcript",
        ),
    )
    append_job(
        repo,
        PHASE,
        JobEndEntry(
            role="build",
            name="alpha",
            runner="haiku",
            status="ok",
            error_kind="none",
            duration_s=10.0,
            pool=("haiku", "opus"),
            policy="preference",
            dropped=("opus: quota",),
            tier_moves=("light -> heavy: quota",),
            job_id="job-1",
            at=UPDATED,
            model="m1",
            prompt_file="0001-build.md",
            transcript_file="0001-build.transcript",
            tokens_total=100,
            cost_usd=1.0,
        ),
    )
    append_job(
        repo,
        PHASE,
        JobEndEntry(
            role="review",
            name="alpha",
            runner="opus",
            status="error",
            error_kind="rate_limit",
            duration_s=5.0,
            pool=("opus",),
            policy="least-used",
            dropped=(),
            tier_moves=(),
            tokens_total=300,
            cost_usd=3.0,
            job_id="job-review",
            at=UPDATED,
        ),
    )
    append_job(
        repo,
        PHASE,
        JobStartEntry(
            job_id="job-2",
            at=UPDATED,
            role="build",
            name="gamma",
            runner="haiku",
            prompt_file="0002-build.md",
            transcript_file="0002-build.transcript",
        ),
    )

    view = phase_deliver_view(repo, PHASE)

    assert view.task_attempts == (
        TaskAttempt(
            task="alpha",
            role="build",
            runner="haiku",
            status="ok",
            error_kind="none",
            at=UPDATED,
            duration_s=10.0,
            tokens_total=100,
            cost_usd=1.0,
            model="m1",
            pool=("haiku", "opus"),
            policy="preference",
            dropped=("opus: quota",),
            tier_moves=("light -> heavy: quota",),
            prompt_file="0001-build.md",
            job_id="job-1",
            transcript_file="0001-build.transcript",
            running=False,
            members=(),
        ),
        TaskAttempt(
            task="alpha",
            role="review",
            runner="opus",
            status="error",
            error_kind="rate_limit",
            at=UPDATED,
            duration_s=5.0,
            tokens_total=300,
            cost_usd=3.0,
            model="",
            pool=("opus",),
            policy="least-used",
            dropped=(),
            tier_moves=(),
            prompt_file=None,
            job_id="job-review",
            transcript_file=None,
            running=False,
            members=(),
        ),
        TaskAttempt(
            task="gamma",
            role="build",
            runner="haiku",
            status="interrupted",
            error_kind="none",
            at=UPDATED,
            duration_s=None,
            tokens_total=None,
            cost_usd=None,
            model="",
            pool=(),
            policy="",
            dropped=(),
            tier_moves=(),
            prompt_file="0002-build.md",
            job_id="job-2",
            transcript_file="0002-build.transcript",
            running=False,
            members=(),
        ),
    )
    assert view.role_costs == (
        RoleCost(role="build", jobs=1, tokens_total=100, cost_usd=1.0, share=0.25),
        RoleCost(role="review", jobs=1, tokens_total=300, cost_usd=3.0, share=0.75),
    )
    assert view.totals == DeliverTotals(
        cost_usd=4.0,
        tokens_total=400,
        verify_rounds=0,
        elapsed_s=15.0,
        wait_s=0.0,
    )


def test_a_phase_with_no_deliver_logs_uses_canon_execution_reports(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    alpha = _task("alpha")
    other = _task("other", phase="elsewhere")
    old = _task("old", state="superseded")
    reports = (
        _report("alpha", cost=0.42, tokens=1200, recorded_at="2026-12-13T08:05:00Z"),
        _report("other", cost=9.0, tokens=50, recorded_at="2026-12-13T08:06:00Z"),
        _report("old", cost=5.0, tokens=20, recorded_at="2026-12-13T08:04:00Z"),
    )

    view = phase_deliver_view(repo, PHASE, tasks=(alpha, other, old), reports=reports)

    assert not phase_deliver_dir(repo, PHASE).exists()
    assert view.run is None
    assert view.event_groups == ()
    assert view.task_attempts == (
        TaskAttempt(
            task="alpha",
            role="",
            runner="claude",
            status="pass",
            error_kind="none",
            at="2026-12-13T08:05:00Z",
            duration_s=61.5,
            tokens_total=1200,
            cost_usd=0.42,
            model="opus",
            pool=("a", "b"),
            policy="preference",
            dropped=("codex",),
            tier_moves=("light->heavy",),
            prompt_file=None,
            transcript_file=None,
            running=False,
            job_id=None,
            members=(),
        ),
    )
    assert view.role_costs == (
        RoleCost(role="", jobs=1, tokens_total=1200, cost_usd=0.42, share=1.0),
    )
    assert view.totals == DeliverTotals(
        cost_usd=0.42,
        tokens_total=1200,
        verify_rounds=0,
        elapsed_s=61.5,
        wait_s=0.0,
    )


def test_a_job_log_keeps_its_cost_and_a_report_fills_a_task_with_no_job(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    append_job(
        repo,
        PHASE,
        JobEndEntry(
            role="build",
            name="alpha",
            runner="haiku",
            status="ok",
            error_kind="none",
            duration_s=4.0,
            pool=("haiku",),
            policy="preference",
            dropped=(),
            tier_moves=(),
            tokens_total=10,
            cost_usd=2.0,
            job_id="job-alpha",
            at=UPDATED,
        ),
    )
    append_job(
        repo,
        PHASE,
        JobEndEntry(
            role="build",
            name="id-beta",
            runner="haiku",
            status="ok",
            error_kind="none",
            duration_s=4.0,
            pool=("haiku",),
            policy="preference",
            dropped=(),
            tier_moves=(),
            tokens_total=10,
            cost_usd=2.0,
            job_id="job-beta",
            at=UPDATED,
        ),
    )
    tasks = (
        _task("alpha"),
        _task("beta"),
        _task("gamma"),
        _task("delta", phase="elsewhere"),
    )
    reports = (
        _report("alpha", cost=9.0, tokens=900, recorded_at="2026-12-13T08:01:00Z"),
        _report("beta", cost=8.0, tokens=800, recorded_at="2026-12-13T08:02:00Z"),
        _report("gamma", cost=2.0, tokens=20, recorded_at="2026-12-13T08:03:00Z"),
        _report("delta", cost=7.0, tokens=70, recorded_at="2026-12-13T08:04:00Z"),
    )

    view = phase_deliver_view(repo, PHASE, tasks=tasks, reports=reports)

    assert [attempt.task for attempt in view.task_attempts] == ["alpha", "id-beta", "gamma"]
    assert [attempt.cost_usd for attempt in view.task_attempts] == [2.0, 2.0, 2.0]
    assert view.task_attempts[2].runner == "claude"
    assert view.totals.cost_usd == 6.0
    assert view.totals.tokens_total == 40


def test_a_batch_with_members_covers_each_member_report_and_keeps_canon_only_work(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    append_job(
        repo,
        PHASE,
        JobEndEntry(
            role="batch",
            name="alpha+1",
            runner="haiku",
            status="ok",
            error_kind="none",
            duration_s=4.0,
            pool=("haiku",),
            policy="preference",
            dropped=(),
            tier_moves=(),
            tokens_total=30,
            cost_usd=3.0,
            job_id="job-batch",
            at=UPDATED,
            members=("alpha", "beta"),
        ),
    )
    tasks = (_task("alpha"), _task("beta"), _task("gamma"))
    reports = (
        _report("alpha", cost=1.0, tokens=10, recorded_at="2026-12-13T08:01:00Z"),
        _report("beta", cost=1.0, tokens=10, recorded_at="2026-12-13T08:02:00Z"),
        _report("gamma", cost=2.0, tokens=20, recorded_at="2026-12-13T08:03:00Z"),
    )

    view = phase_deliver_view(repo, PHASE, tasks=tasks, reports=reports)

    assert [attempt.task for attempt in view.task_attempts] == ["alpha+1", "gamma"]
    assert view.task_attempts[0].members == ("alpha", "beta")
    assert view.totals.cost_usd == 5.0
    assert view.totals.tokens_total == 50


def test_a_batch_log_without_members_leaves_every_report_visible(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    append_job(
        repo,
        PHASE,
        JobEndEntry(
            role="batch",
            name="alpha+1",
            runner="haiku",
            status="ok",
            error_kind="none",
            duration_s=4.0,
            pool=("haiku",),
            policy="preference",
            dropped=(),
            tier_moves=(),
            tokens_total=30,
            cost_usd=3.0,
            job_id="job-batch",
            at=UPDATED,
            members=(),
        ),
    )
    tasks = (_task("alpha"), _task("beta"))
    reports = (
        _report("alpha", cost=1.0, tokens=10, recorded_at="2026-12-13T08:01:00Z"),
        _report("beta", cost=1.0, tokens=10, recorded_at="2026-12-13T08:02:00Z"),
    )

    view = phase_deliver_view(repo, PHASE, tasks=tasks, reports=reports)

    assert [attempt.task for attempt in view.task_attempts] == ["alpha+1", "alpha", "beta"]
    assert view.task_attempts[0].members == ()


def test_legacy_job_summaries_become_finished_attempts_with_no_job_id_or_time(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    path = jobs_path(repo, PHASE)
    path.parent.mkdir(parents=True)
    legacy = {
        "role": "build",
        "name": "alpha",
        "status": "ok",
        "error_kind": "none",
        "runner": "claude-cli",
        "model": None,
        "tokens_total": 790373,
        "cost_usd": 0.69,
        "duration_s": 341.0,
    }
    path.write_text(json.dumps(legacy) + "\n", encoding="utf-8")

    view = phase_deliver_view(repo, PHASE, tasks=(_task("alpha"),))

    assert view.task_attempts == (
        TaskAttempt(
            task="alpha",
            role="build",
            runner="claude-cli",
            status="ok",
            error_kind="none",
            at=None,
            duration_s=341.0,
            tokens_total=790373,
            cost_usd=0.69,
            model="",
            pool=(),
            policy="",
            dropped=(),
            tier_moves=(),
            prompt_file=None,
            transcript_file=None,
            running=False,
            job_id=None,
            members=(),
        ),
    )
    assert view.role_costs == (
        RoleCost(role="build", jobs=1, tokens_total=790373, cost_usd=0.69, share=1.0),
    )


def test_runner_pools_report_pause_quota_and_the_open_assignment(tmp_path: Path) -> None:
    repo = _repo(tmp_path, AGENTS)
    stamps = iter([100.0, 200.0, 100.0, 200.0, 300.0, 950.0, 960.0, 990.0])
    ledger = Ledger(ledger_path(repo), lambda: next(stamps))
    ledger.end("w1", "warming", "crash")
    ledger.end("w2", "warming", "crash")
    ledger.end("p1", "paused", "crash")
    ledger.end("p2", "paused", "crash")
    ledger.end("p3", "paused", "crash")
    limited = ledger.start("limited", ("limited",))
    ledger.end(limited, "limited", "none")
    write_run_state(repo, _state())
    ledger.start("busy", ("busy",), PHASE, "build", "alpha")

    view = phase_deliver_view(repo, PHASE, now=NOW)

    assert view.runners == RunnerPoolsView(
        tiers=(
            TierPool(tier="light", policy="least-used", runners=("paused", "warming", "limited")),
            TierPool(tier="heavy", policy="preference", runners=("busy",)),
        ),
        runners=(
            RunnerStatus(
                name="paused",
                state="paused",
                phase=None,
                role=None,
                task=None,
                fault_streak=3,
                cooldown_end=1_200.0,
                quota_used=0,
                quota_max=None,
                quota_reset=None,
            ),
            RunnerStatus(
                name="warming",
                state="idle",
                phase=None,
                role=None,
                task=None,
                fault_streak=2,
                cooldown_end=None,
                quota_used=0,
                quota_max=None,
                quota_reset=None,
            ),
            RunnerStatus(
                name="limited",
                state="quota",
                phase=None,
                role=None,
                task=None,
                fault_streak=0,
                cooldown_end=None,
                quota_used=1,
                quota_max=1,
                quota_reset=1_050.0,
            ),
            RunnerStatus(
                name="busy",
                state="busy",
                phase=PHASE,
                role="build",
                task="alpha",
                fault_streak=0,
                cooldown_end=None,
                quota_used=1,
                quota_max=1,
                quota_reset=1_090.0,
            ),
        ),
    )


def test_fingerprint_follows_logs_and_which_transcripts_exist(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    first = deliver_fingerprint(repo)
    assert deliver_fingerprint(repo) == first

    directory = phase_deliver_dir(repo, PHASE)
    directory.mkdir(parents=True)
    transcript = directory / "0001-build.transcript"
    transcript.write_text("trace\n", encoding="utf-8")
    with_phase = deliver_fingerprint(repo)
    assert with_phase != first
    assert deliver_fingerprint(repo) == with_phase

    transcript.write_text("trace\nmore\n", encoding="utf-8")
    assert deliver_fingerprint(repo) == with_phase

    transcript.unlink()
    assert deliver_fingerprint(repo) != with_phase
    transcript.write_text("trace\n", encoding="utf-8")

    note = directory / "0001-build.md"
    note.write_text("one\n", encoding="utf-8")
    with_note = deliver_fingerprint(repo)
    note.write_text("one\ntwo\n", encoding="utf-8")
    assert deliver_fingerprint(repo) != with_note
    note.unlink()

    jobs = directory / "jobs.jsonl"
    jobs.write_text('{"event":"end"}\n', encoding="utf-8")
    with_jobs = deliver_fingerprint(repo)
    assert with_jobs != with_phase
    with jobs.open("a", encoding="utf-8") as handle:
        handle.write('{"event":"end","role":"build"}\n')
    assert deliver_fingerprint(repo) != with_jobs


@pytest.mark.parametrize(
    ("name", "match"),
    [
        ("../secret.transcript", "bare filename"),
        ("nested/job.transcript", "bare filename"),
        ("notes.txt", "must end in"),
    ],
)
def test_a_transcript_name_cannot_escape_the_phase_directory(
    tmp_path: Path, name: str, match: str
) -> None:
    repo = _repo(tmp_path)

    with pytest.raises(TelemetryError, match=match):
        read_deliver_transcript(repo, PHASE, name)


def test_transcript_tail_is_bounded_and_an_escaping_symlink_is_refused(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    directory = phase_deliver_dir(repo, PHASE)
    directory.mkdir(parents=True)
    body = "ABCDEFGHIJ"
    (directory / "0001-build.transcript").write_text(body, encoding="utf-8")
    (directory / "0001-build.md").write_text("prompt\n", encoding="utf-8")
    (directory / "alias.transcript").symlink_to("0001-build.transcript")
    secret = tmp_path / "secret.transcript"
    secret.write_text("secret\n", encoding="utf-8")
    (directory / "linked.transcript").symlink_to(secret)
    outside = directory.parent / "other.transcript"
    outside.write_text("other\n", encoding="utf-8")
    (directory / "up.transcript").symlink_to(outside)

    assert read_deliver_transcript(repo, PHASE, "0001-build.transcript", max_bytes=4) == (
        TranscriptTail(text="GHIJ", truncated=True)
    )
    assert read_deliver_transcript(repo, PHASE, "0001-build.transcript", max_bytes=0) == (
        TranscriptTail(text="", truncated=True)
    )
    assert read_deliver_transcript(repo, PHASE, "0001-build.transcript", max_bytes=10) == (
        TranscriptTail(text=body, truncated=False)
    )
    assert read_deliver_transcript(repo, PHASE, "alias.transcript", max_bytes=4) == (
        TranscriptTail(text="GHIJ", truncated=True)
    )
    assert read_deliver_transcript(repo, PHASE, "0001-build.md") == TranscriptTail(
        text="prompt\n", truncated=False
    )
    with pytest.raises(TelemetryError, match="outside"):
        read_deliver_transcript(repo, PHASE, "linked.transcript")
    with pytest.raises(TelemetryError, match="outside"):
        read_deliver_transcript(repo, PHASE, "up.transcript")
    with pytest.raises(ValueError, match="max_bytes"):
        read_deliver_transcript(repo, PHASE, "0001-build.transcript", max_bytes=-1)


def test_a_live_run_counts_elapsed_from_now(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    write_run_state(repo, _state())
    started = datetime.fromisoformat(STARTED.replace("Z", "+00:00")).timestamp()

    view = phase_deliver_view(repo, PHASE, now=started + 45)

    assert view.totals.elapsed_s == 45.0


def test_a_dead_run_leaves_an_open_job_interrupted_and_the_runner_idle(tmp_path: Path) -> None:
    repo = _repo(tmp_path, AGENTS)
    write_run_state(repo, _state(pid=_dead_pid()))
    append_job(
        repo,
        PHASE,
        JobStartEntry(
            job_id="job-open",
            at=STARTED,
            role="build",
            name="alpha",
            runner="busy",
        ),
    )
    Ledger(ledger_path(repo)).start("busy", ("busy",), PHASE, "build", "alpha")

    view = phase_deliver_view(repo, PHASE, now=NOW)

    assert view.run is not None and view.run.status == "stopped"
    assert view.task_attempts[0].running is False
    assert view.task_attempts[0].status == "interrupted"
    busy = next(runner for runner in view.runners.runners if runner.name == "busy")
    assert busy.state != "busy"
    assert busy.phase is None


def test_a_live_open_job_keeps_the_runner_busy(tmp_path: Path) -> None:
    repo = _repo(tmp_path, AGENTS)
    write_run_state(repo, _state())
    append_job(
        repo,
        PHASE,
        JobStartEntry(
            job_id="job-open",
            at=STARTED,
            role="build",
            name="alpha",
            runner="busy",
        ),
    )
    Ledger(ledger_path(repo)).start("busy", ("busy",), PHASE, "build", "alpha")

    view = phase_deliver_view(repo, PHASE, now=NOW)

    assert view.task_attempts[0].running is True
    busy = next(runner for runner in view.runners.runners if runner.name == "busy")
    assert busy.state == "busy"


def test_malformed_event_stats_are_rejected(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    append_event(
        repo,
        PHASE,
        DeliverEvent(
            at=STARTED,
            group="wave-1",
            scope=PHASE,
            kind="JOB",
            summary="done",
            stats={"cost_usd": "nope", "tokens_total": 10},
        ),
    )

    with pytest.raises(TelemetryError, match="cost_usd must be a number"):
        phase_deliver_view(repo, PHASE)


def test_review_verify_events_do_not_count_as_verify_rounds(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    append_event(
        repo,
        PHASE,
        DeliverEvent(
            at=STARTED,
            group="phase-verify",
            scope=PHASE,
            kind="VERIFY",
            summary="checks passed",
        ),
    )
    append_event(
        repo,
        PHASE,
        DeliverEvent(
            at=UPDATED,
            group="review",
            scope=PHASE,
            kind="VERIFY",
            summary="review: PASS",
        ),
    )

    assert phase_deliver_view(repo, PHASE).totals.verify_rounds == 1


@pytest.mark.parametrize("max_bytes", [6, 100])
def test_transcript_tail_reads_a_file_that_is_still_being_written(
    tmp_path: Path, max_bytes: int
) -> None:
    repo = _repo(tmp_path)
    directory = phase_deliver_dir(repo, PHASE)
    directory.mkdir(parents=True)
    with (directory / "0001-build.transcript").open("wb") as writer:
        writer.write("running é".encode()[:-1])
        writer.flush()

        tail = read_deliver_transcript(repo, PHASE, "0001-build.transcript", max_bytes=max_bytes)

    assert tail.text.endswith("ng \ufffd")
