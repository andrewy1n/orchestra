from __future__ import annotations

import io
from pathlib import Path

import pytest
from deliver_run_support import FakeRunner, start_run
from deliver_support import PHASE, make_world

from orchestra.canon.project import Project
from orchestra.conductor.agents.runs import STOP_LABELS
from orchestra.conductor.agents.telemetry import EventOwner, read_events
from orchestra.conductor.landing.repair_round import RepairFailure, RepairRoundEnd
from orchestra.conductor.tasks import wave
from orchestra.conductor.tasks.close import task_close
from orchestra.conductor.tasks.task_landing import TaskLanding, land_and_close
from orchestra.stage.deliver import build_loop, verify_loop
from orchestra.stage.deliver.evidence import STOP_REASON_PRIORITY, StopReason, stop_owner
from orchestra.stage.deliver.progress import Progress, log_directory
from orchestra.tools.git import Git


@pytest.mark.parametrize("reason", STOP_REASON_PRIORITY)
def test_blocked_event_records_reason_and_derives_owner(tmp_path: Path, reason: StopReason) -> None:
    Git(tmp_path).text("init")
    progress = Progress(log_directory(tmp_path, "ph"), io.StringIO(), repo=tmp_path, phase="ph")
    expected: EventOwner = (
        "environment" if reason in ("environment", "base-failure") else "contract"
    )

    progress.record_blocked("build", "ph", "human-readable blocker", reason=reason)

    (event,) = read_events(tmp_path, "ph")
    assert stop_owner(reason) == expected
    assert (event.kind, event.owner, event.fields) == ("BLOCKED", expected, {"reason": reason})
    assert event.excerpt == "human-readable blocker"


def _assert_stop(repo: Path, reason: StopReason) -> None:
    (event,) = [event for event in read_events(repo, PHASE) if event.kind == "BLOCKED"]
    assert (event.owner, event.fields["reason"]) == ("contract", reason)


def test_task_close_waiting_for_a_human(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, repo = make_world(tmp_path)
    runner = FakeRunner()

    def pending(project: Project, repo: Path, task: str, evidence_path: Path) -> TaskLanding:
        landed = land_and_close(project, repo, task, evidence_path).landed
        return TaskLanding(
            landed,
            task_close.Closure("in_progress", task_close.CODE_PENDING_HUMAN, ("choose a design",)),
        )

    monkeypatch.setattr(build_loop, "land_and_close", pending)
    assert build_loop.build(start_run(project, repo, runner)) == "task a: choose a design"
    assert runner.roles() == ["build"]
    _assert_stop(repo, "needs-human")


def test_repair_has_no_recorded_failure(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path)
    run = start_run(project, repo, FakeRunner())
    assert build_loop.build(run) is None

    assert verify_loop.repair(run, None, failures=()) == (
        "a check or the review did not pass, and the store records no failure to repair"
    )
    _assert_stop(repo, "repair-no-input")


def test_repair_lane_did_not_merge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, repo = make_world(tmp_path)
    run = start_run(project, repo, FakeRunner())
    assert build_loop.build(run) is None

    def conflicted(
        project: Project,
        repo: Path,
        phase: str,
        *,
        round_number: int,
        base_revision: str,
        lanes: list[str],
        failure_fingerprints: list[str],
        addressed: list[str],
        outcome: str,
        summary: str,
        integrate: bool,
        reports: dict[str, str],
    ) -> RepairRoundEnd:
        return RepairRoundEnd(
            phase,
            round_number,
            base_revision,
            base_revision,
            tuple(lanes),
            (),
            (),
            lanes[0],
            "stalled",
            "",
        )

    monkeypatch.setattr(verify_loop, "end_repair_round", conflicted)
    failure = RepairFailure(
        fingerprint="check:clean",
        source="check",
        files=("a.txt",),
        requirements=("R1",),
        summary="failed check",
    )
    assert verify_loop.repair(run, None, failures=(failure,)) == (
        "repair round 1: lane lane-1 did not merge"
    )
    _assert_stop(repo, "unmerged")


def test_done_task_did_not_merge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    project, repo = make_world(tmp_path)
    assert build_loop.build(start_run(project, repo, FakeRunner())) is None

    def skipped(project: Project, repo: Path, phase: str) -> wave.WaveEnd:
        return wave.WaveEnd(phase, (), (("a", "branch missing"),), "")

    monkeypatch.setattr(wave, "end", skipped)
    assert build_loop.build(start_run(project, repo, FakeRunner())) == (
        "done tasks did not merge: a (branch missing)"
    )
    _assert_stop(repo, "unmerged")


def test_every_stop_reason_has_a_label_for_people() -> None:
    assert set(STOP_REASON_PRIORITY) <= set(STOP_LABELS)
