from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from orchestra.conductor.agents.ledger import JobStart, Ledger, LedgerError
from orchestra.conductor.agents.telemetry import (
    DeliverEvent,
    JobEndEntry,
    JobStartEntry,
    LegacyJobEntry,
    RunFlags,
    RunState,
    RunStatus,
    RunTime,
    TelemetryError,
    append_event,
    append_job,
    append_run_time,
    deliver_root,
    events_path,
    jobs_path,
    phase_deliver_dir,
    read_deliver_transcript,
    read_deliver_transcript_tail,
    read_events,
    read_jobs,
    read_run_state,
    read_run_times,
    run_state_path,
    run_times_path,
    write_run_state,
)
from orchestra.tools.git import Git

PHASE = "deliver-observability-backend"
STARTED = "2026-12-13T07:00:00Z"
UPDATED = "2026-12-13T07:01:00Z"


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git = Git(root)
    git.run("init", "-q")
    git.run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init", "--allow-empty")
    return root


def _state(
    *,
    pid: int | None = None,
    status: RunStatus = "running",
    stage: str = "build",
    flags: RunFlags | None = None,
    waiting_until: str | None = None,
    waiting_reason: str | None = None,
    blocker: str | None = None,
) -> RunState:
    return RunState(
        pid=os.getpid() if pid is None else pid,
        phase=PHASE,
        status=status,
        stage=stage,
        started_at=STARTED,
        updated_at=UPDATED,
        flags=RunFlags() if flags is None else flags,
        waiting_until=waiting_until,
        waiting_reason=waiting_reason,
        blocker=blocker,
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


def test_phase_logs_live_under_the_git_common_dir(tmp_path: Path) -> None:
    primary = _repo(tmp_path)
    Git(primary).run("worktree", "add", "-q", str(tmp_path / "other"))
    common = Git(primary).common_dir()
    directory = common / "orchestra" / "deliver" / PHASE

    assert deliver_root(primary) == common / "orchestra" / "deliver"
    assert phase_deliver_dir(primary, PHASE) == directory
    assert run_state_path(primary, PHASE) == directory / "run.json"
    assert events_path(primary, PHASE) == directory / "events.jsonl"
    assert jobs_path(primary, PHASE) == directory / "jobs.jsonl"
    assert phase_deliver_dir(tmp_path / "other", PHASE) == directory


def test_a_phase_name_cannot_escape_the_deliver_directory(tmp_path: Path) -> None:
    with pytest.raises(TelemetryError, match="single directory name"):
        phase_deliver_dir(tmp_path, "../other")


def test_run_times_round_trip_in_the_phase_deliver_directory(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    first = RunTime(started_at=STARTED, ended_at=UPDATED)
    second = RunTime(started_at=UPDATED, ended_at="2026-12-13T07:02:00Z")

    assert run_times_path(repo, PHASE) == phase_deliver_dir(repo, PHASE) / "run-times.jsonl"
    assert read_run_times(repo, PHASE) == []
    append_run_time(repo, PHASE, first)
    append_run_time(repo, PHASE, second)

    assert read_run_times(repo, PHASE) == [first, second]


def test_a_malformed_run_time_line_names_the_path(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    path = run_times_path(repo, PHASE)
    path.parent.mkdir(parents=True)
    path.write_text('{"started_at": "bad"}\n', encoding="utf-8")

    with pytest.raises(TelemetryError, match=r"run-times\.jsonl:1") as raised:
        read_run_times(repo, PHASE)
    assert str(path) in str(raised.value)

    with pytest.raises(TelemetryError, match=r"run-times\.jsonl:1") as appended:
        append_run_time(repo, PHASE, RunTime(started_at=STARTED, ended_at=UPDATED))
    assert str(path) in str(appended.value)


@pytest.mark.parametrize(
    ("started", "ended"),
    [
        ("not-a-timestamp", UPDATED),
        (STARTED, "2026-12-13T07:01:00+02:00"),
        ("2026-12-13T07:00:00", UPDATED),
    ],
)
def test_a_run_time_timestamp_must_be_iso_8601_utc(
    tmp_path: Path, started: str, ended: str
) -> None:
    repo = _repo(tmp_path)
    path = run_times_path(repo, PHASE)
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps({"started_at": started, "ended_at": ended}) + "\n",
        encoding="utf-8",
    )

    with pytest.raises(TelemetryError, match=r"run-times\.jsonl:1"):
        read_run_times(repo, PHASE)


def test_run_json_replaces_a_complete_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    write_run_state(repo, _state(stage="build"))
    path = run_state_path(repo, PHASE)
    seen: dict[str, str] = {}
    real_replace = os.replace

    def spy(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        seen["temp"] = Path(src).read_text(encoding="utf-8")
        seen["previous"] = Path(dst).read_text(encoding="utf-8")
        real_replace(src, dst)

    monkeypatch.setattr("orchestra.conductor.agents.telemetry.os.replace", spy)

    write_run_state(repo, _state(stage="verify"))

    assert json.loads(seen["temp"])["stage"] == "verify"
    assert json.loads(seen["previous"])["stage"] == "build"
    assert json.loads(path.read_text(encoding="utf-8"))["stage"] == "verify"
    assert list(path.parent.glob(".run.json.*.tmp")) == []


def test_a_failed_replace_keeps_the_previous_run_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    write_run_state(repo, _state(stage="build"))
    path = run_state_path(repo, PHASE)

    def fail(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        assert json.loads(Path(src).read_text(encoding="utf-8"))["stage"] == "verify"
        raise OSError("replace failed")

    monkeypatch.setattr("orchestra.conductor.agents.telemetry.os.replace", fail)

    with pytest.raises(OSError, match="replace failed"):
        write_run_state(repo, _state(stage="verify"))

    assert json.loads(path.read_text(encoding="utf-8"))["stage"] == "build"
    assert list(path.parent.glob(".run.json.*.tmp")) == []


def test_run_state_round_trips_optional_fields(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    state = _state(
        status="waiting",
        stage="route",
        flags=RunFlags(prefer=("haiku",), exclude=("opus",), runner=None),
        waiting_until="2026-12-13T07:05:00Z",
        waiting_reason="quota",
    )

    write_run_state(repo, state)

    assert read_run_state(repo, PHASE) == state
    assert read_run_state(repo, "other-phase") is None


def test_a_live_running_pid_stays_running(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    state = _state(pid=os.getpid(), status="running")

    write_run_state(repo, state)

    assert read_run_state(repo, PHASE) == state


def test_a_dead_running_pid_is_reported_stopped_without_rewriting_the_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    write_run_state(repo, _state(pid=_dead_pid(), status="running", stage="build"))

    assert read_run_state(repo, PHASE) == _state(pid=_dead_pid(), status="stopped", stage="build")
    assert (
        json.loads(run_state_path(repo, PHASE).read_text(encoding="utf-8"))["status"] == "running"
    )


def test_a_dead_waiting_pid_is_reported_stopped(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    write_run_state(repo, _state(pid=_dead_pid(), status="waiting", stage="route"))

    assert read_run_state(repo, PHASE) == _state(pid=_dead_pid(), status="stopped", stage="route")


def test_the_transcript_tail_reads_only_the_last_bytes(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    directory = phase_deliver_dir(repo, PHASE)
    directory.mkdir(parents=True)
    (directory / "a.transcript").write_text("0123456789", encoding="utf-8")

    assert read_deliver_transcript_tail(repo, PHASE, "a.transcript", 4) == (b"6789", True)
    assert read_deliver_transcript_tail(repo, PHASE, "a.transcript", 10) == (b"0123456789", False)
    assert read_deliver_transcript_tail(repo, PHASE, "a.transcript", 0) == (b"", True)


def test_a_dead_pid_does_not_change_a_finished_run(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    state = _state(pid=_dead_pid(), status="done", stage="finish")

    write_run_state(repo, state)

    assert read_run_state(repo, PHASE) == state


def test_a_pid_we_cannot_signal_still_counts_as_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    state = _state(pid=_dead_pid(), status="running")
    write_run_state(repo, state)

    def deny(pid: int, signal: int) -> None:
        raise PermissionError

    monkeypatch.setattr("orchestra.conductor.agents.telemetry.os.kill", deny)

    assert read_run_state(repo, PHASE) == state


def test_stopped_is_not_stored(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    write_run_state(repo, _state(status="running"))

    with pytest.raises(TelemetryError, match="stopped"):
        write_run_state(repo, _state(status="stopped"))

    stored = json.loads(run_state_path(repo, PHASE).read_text(encoding="utf-8"))
    assert stored["status"] == "running"


def test_events_round_trip(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    first = DeliverEvent(
        at=STARTED,
        group="wave-1",
        scope="deliver-telemetry-contract",
        kind="WAVE",
        summary="wave started",
        stats={"tasks": 2},
        fields={"runner": "haiku", "nested": {"ok": True}, "names": ["a"]},
    )
    second = DeliverEvent(
        at=UPDATED,
        group="wave-1",
        scope=PHASE,
        kind="BLOCKED",
        summary="quota",
        issue="quota",
        excerpt="waiting for a runner",
        owner="runner",
    )

    assert read_events(repo, PHASE) == []
    append_event(repo, PHASE, first)
    append_event(repo, PHASE, second)

    assert read_events(repo, PHASE) == [first, second]
    assert read_events(repo, PHASE)[0].owner is None


@pytest.mark.parametrize("owner", ["unknown", 1, None])
def test_an_invalid_event_owner_is_rejected(tmp_path: Path, owner: str | int | None) -> None:
    repo = _repo(tmp_path)
    path = events_path(repo, PHASE)
    path.parent.mkdir(parents=True)
    entry = {
        "at": STARTED,
        "group": "build",
        "scope": PHASE,
        "kind": "BLOCKED",
        "summary": "build stopped",
        "owner": owner,
    }
    path.write_text(json.dumps(entry) + "\n", encoding="utf-8")

    with pytest.raises(TelemetryError, match=r"events\.jsonl:1.*owner"):
        read_events(repo, PHASE)


def test_a_malformed_event_line_names_the_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    path = events_path(repo, PHASE)
    path.parent.mkdir(parents=True)
    path.write_text('{"kind": "nope"}\n', encoding="utf-8")

    with pytest.raises(TelemetryError, match=r"events\.jsonl:1"):
        read_events(repo, PHASE)


def test_job_start_and_end_round_trip(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    started = JobStartEntry(
        job_id="job-1",
        at=STARTED,
        role="build",
        name="deliver-telemetry-contract",
        runner="haiku",
        model="m1",
        prompt_file="0001-build.md",
        transcript_file="0001-build.transcript",
    )
    ended = JobEndEntry(
        role="build",
        name="deliver-telemetry-contract",
        runner="haiku",
        status="ok",
        error_kind="none",
        duration_s=8.0,
        pool=("haiku", "opus"),
        policy="preference",
        dropped=("opus: quota",),
        tier_moves=("light -> heavy: quota",),
        job_id="job-1",
        at=UPDATED,
        model="m1",
        prompt_file="0001-build.md",
        transcript_file="0001-build.transcript",
        tokens_total=11,
        cost_usd=0.5,
    )

    assert read_jobs(repo, PHASE) == []
    append_job(repo, PHASE, started)
    append_job(repo, PHASE, ended)

    assert read_jobs(repo, PHASE) == [started, ended]


ROUTED_SUMMARY = {
    "role": "build",
    "name": "ihp-events-endpoint",
    "status": "ok",
    "error_kind": "none",
    "runner": "sol",
    "model": "gpt-6.2-sol",
    "tokens_total": 1651265,
    "cost_usd": None,
    "duration_s": 403.8593715570023,
    "pool": ["sol", "grok", "sonnet"],
    "policy": "round-robin",
    "dropped": [],
    "tier_moves": [],
}
UNROUTED_SUMMARY = {
    "role": "build",
    "name": "runner-pool-config",
    "status": "ok",
    "error_kind": "none",
    "runner": "claude-cli",
    "model": None,
    "tokens_total": 790373,
    "cost_usd": 0.6908768,
    "duration_s": 341.03241916303523,
}


def _write_jobs(repo: Path, *lines: dict[str, object]) -> None:
    path = jobs_path(repo, PHASE)
    path.parent.mkdir(parents=True)
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")


def test_a_legacy_job_summary_with_routing_is_parsed_strictly(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _write_jobs(repo, ROUTED_SUMMARY)

    assert read_jobs(repo, PHASE) == [
        LegacyJobEntry(
            role="build",
            name="ihp-events-endpoint",
            runner="sol",
            status="ok",
            error_kind="none",
            duration_s=403.8593715570023,
            model="gpt-6.2-sol",
            tokens_total=1651265,
            cost_usd=None,
            pool=("sol", "grok", "sonnet"),
            policy="round-robin",
            dropped=(),
            tier_moves=(),
        )
    ]


def test_the_oldest_legacy_job_summary_leaves_routing_absent(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _write_jobs(repo, UNROUTED_SUMMARY)

    (entry,) = read_jobs(repo, PHASE)

    assert isinstance(entry, LegacyJobEntry)
    assert (entry.pool, entry.policy, entry.dropped, entry.tier_moves) == (None,) * 4
    assert entry.cost_usd == 0.6908768


def test_a_log_can_mix_legacy_summaries_with_start_and_end_lines(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _write_jobs(repo, ROUTED_SUMMARY, UNROUTED_SUMMARY)
    started = JobStartEntry(
        job_id="j1", at="2026-12-13T08:00:00Z", role="build", name="a", runner="r"
    )
    append_job(repo, PHASE, started)

    rows = read_jobs(repo, PHASE)

    assert [type(row) for row in rows] == [LegacyJobEntry, LegacyJobEntry, JobStartEntry]
    assert rows[2] == started


def test_a_jobs_line_matching_no_known_shape_is_rejected_with_its_location(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    _write_jobs(repo, ROUTED_SUMMARY, {**ROUTED_SUMMARY, "surprise": 1})

    with pytest.raises(TelemetryError, match=r"jobs\.jsonl:2: event is required; keys .*surprise"):
        read_jobs(repo, PHASE)


def test_a_legacy_summary_with_a_bad_value_is_rejected(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _write_jobs(repo, {**ROUTED_SUMMARY, "duration_s": "slow"})

    with pytest.raises(TelemetryError, match=r"jobs\.jsonl:1: duration_s must be a number"):
        read_jobs(repo, PHASE)


def test_a_legacy_summary_missing_a_key_is_rejected(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    line = {key: value for key, value in ROUTED_SUMMARY.items() if key != "tier_moves"}
    _write_jobs(repo, line)

    with pytest.raises(TelemetryError, match=r"jobs\.jsonl:1: event is required"):
        read_jobs(repo, PHASE)


def test_a_legacy_runner_line_omits_phase_role_and_task(tmp_path: Path) -> None:
    path = tmp_path / "runners.jsonl"
    path.write_text(
        '{"event": "start", "job": "j", "runner": "a", "pool": ["a", "b"], "at": 1}\n',
        encoding="utf-8",
    )

    assert Ledger(path).lines() == [JobStart("j", "a", ("a", "b"), 1.0)]


def test_a_null_runner_tag_is_absent(tmp_path: Path) -> None:
    path = tmp_path / "runners.jsonl"
    path.write_text(
        '{"event": "start", "job": "j", "runner": "a", "pool": ["a"], "at": 1, "phase": null}\n',
        encoding="utf-8",
    )

    assert Ledger(path).lines() == [JobStart("j", "a", ("a",), 1.0)]


def test_a_mistyped_runner_tag_fails_the_line(tmp_path: Path) -> None:
    path = tmp_path / "runners.jsonl"
    path.write_text(
        '{"event": "start", "job": "j", "runner": "a", "pool": ["a"], "at": 1, "role": 2}\n',
        encoding="utf-8",
    )

    with pytest.raises(LedgerError, match=r"runners\.jsonl:1"):
        Ledger(path).lines()


def test_ledger_start_tags_phase_role_and_task(tmp_path: Path) -> None:
    path = tmp_path / "runners.jsonl"
    ledger = Ledger(path, lambda: 1.0)

    job = ledger.start("a", ("a", "b"), "observability", "build", "deliver-telemetry-contract")
    plain = ledger.start("b", ("b",))

    assert ledger.lines() == [
        JobStart(job, "a", ("a", "b"), 1.0, "observability", "build", "deliver-telemetry-contract"),
        JobStart(plain, "b", ("b",), 1.0),
    ]
    tagged, untagged = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert tagged["phase"] == "observability"
    assert tagged["role"] == "build"
    assert tagged["task"] == "deliver-telemetry-contract"
    assert "phase" not in untagged
    assert "role" not in untagged
    assert "task" not in untagged


def test_a_transcript_and_a_prompt_in_the_phase_directory_can_be_read(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    directory = phase_deliver_dir(repo, PHASE)
    directory.mkdir(parents=True)
    (directory / "0001-build.transcript").write_text("trace\n", encoding="utf-8")
    (directory / "0001-build.md").write_text("prompt\n", encoding="utf-8")
    (directory / "alias.transcript").symlink_to("0001-build.transcript")

    assert read_deliver_transcript(repo, PHASE, "0001-build.transcript") == "trace\n"
    assert read_deliver_transcript(repo, PHASE, "0001-build.md") == "prompt\n"
    assert read_deliver_transcript(repo, PHASE, "alias.transcript") == "trace\n"


@pytest.mark.parametrize(
    "name",
    [
        "../secret.transcript",
        "nested/job.transcript",
        "notes.txt",
        "..",
        "a..b.transcript",
        r"job.transcript\..",
    ],
)
def test_a_transcript_name_must_be_a_bare_log_file(tmp_path: Path, name: str) -> None:
    repo = _repo(tmp_path)

    with pytest.raises(TelemetryError, match="transcript"):
        read_deliver_transcript(repo, PHASE, name)


def test_a_transcript_symlink_outside_the_phase_directory_is_refused(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    directory = phase_deliver_dir(repo, PHASE)
    directory.mkdir(parents=True)
    secret = tmp_path / "secret.transcript"
    secret.write_text("secret\n", encoding="utf-8")
    (directory / "linked.transcript").symlink_to(secret)
    outside = deliver_root(repo) / "other.transcript"
    outside.write_text("other\n", encoding="utf-8")
    (directory / "up.transcript").symlink_to(outside)

    with pytest.raises(TelemetryError, match="outside"):
        read_deliver_transcript(repo, PHASE, "linked.transcript")
    with pytest.raises(TelemetryError, match="outside"):
        read_deliver_transcript(repo, PHASE, "up.transcript")


def test_a_missing_transcript_is_refused(tmp_path: Path) -> None:
    repo = _repo(tmp_path)

    with pytest.raises(TelemetryError, match="not in the phase"):
        read_deliver_transcript(repo, PHASE, "missing.transcript")


def test_a_jobs_end_without_job_id_is_rejected(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    path = jobs_path(repo, PHASE)
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "event": "end",
                "role": "build",
                "name": "a",
                "status": "ok",
                "error_kind": "none",
                "runner": "claude-cli",
                "duration_s": 1,
                "pool": ["claude-cli"],
                "policy": "preference",
                "dropped": [],
                "tier_moves": [],
                "at": UPDATED,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    with pytest.raises(TelemetryError, match="job_id is required"):
        read_jobs(repo, PHASE)
