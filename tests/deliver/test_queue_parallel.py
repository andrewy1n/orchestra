from __future__ import annotations

import io
import signal
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from threading import Barrier, Event, Thread, current_thread, get_ident

import pytest
from deliver_run_support import Call, FakeClock
from deliver_support import git

from orchestra.canon.errors import StoreLockError
from orchestra.canon.types import JsonObject
from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents.ledger import JobStart, Ledger, ledger_path
from orchestra.stage.deliver import job, milestone, queue_run, queue_store
from tests.deliver.test_milestone_loop import MilestonePulls, runner, world
from tests.deliver.test_queue_run import driver, run_directory, standalone
from tests.stage.test_plan_write import reply

PLUGIN_CHECK = """
[verification.trust_surface]
paths = ["protected/**"]

[checks.trust]
kind = "static"
plugin = "meta-trust-surface"
timeout = 60

[levels.trust]
trigger = "task-close"
budget = 60
checks = ["trust"]
"""


def queued(repo: Path, *slugs: str) -> Path:
    workspace = Workspace(repo)
    for slug in slugs:
        standalone(workspace.open(), slug)
        queue_store.add(workspace, repo, slug, phase=True)
    return queue_store.directory(repo)


class ClaimLog(io.StringIO):
    def __init__(self, held: Event) -> None:
        super().__init__()
        self.held = held

    def write(self, text: str) -> int:
        if "held by overlapping phase" in text:
            self.held.set()
        return super().write(text)


@pytest.mark.parametrize("overlapping", [False, True])
def test_parallel_build_obeys_phase_claims(tmp_path: Path, overlapping: bool) -> None:
    _, repo, origin = world(tmp_path, config=PLUGIN_CHECK)
    root = queued(repo, "first", "second")
    run_dir = run_directory(root)
    client = MilestonePulls(repo, origin)
    adapter = runner()
    normal = adapter.behave
    building = Barrier(2)
    held = Event()
    first_build = Event()
    stream = ClaimLog(held)

    def fake_job(call: Call) -> str | None:
        if call.role == "plan":
            first = call.prompt.startswith("# Plan phase first ")
            slug = "first" if first else "second"
            answer = reply().replace('"slug": "task"', f'"slug": "{slug}-task"')
            if not first:
                answer = answer.replace("test_new.py", "test_second.py")
                if not overlapping:
                    answer = answer.replace("`module.py`", "`base.txt`").replace(
                        '"module.py"', '"base.txt"'
                    )
            return answer
        if call.role == "build":
            assert [item["status"] for item in queue_store.items(root)] == [
                "running",
                "running",
            ] or (overlapping and held.is_set())
            for task, tree in call.tasks.items():
                if overlapping:
                    if not first_build.is_set():
                        first_build.set()
                        assert held.wait(10)
                else:
                    building.wait(10)
                path = "base.txt" if task == "second-task" and not overlapping else "module.py"
                (tree / path).write_text(f"result = {task!r}\n")
            return None
        value = normal(call)
        assert value is None or isinstance(value, str)
        return value

    adapter.behave = fake_job
    queue = replace(driver(repo, adapter, client, FakeClock()), clock=time.time, stream=stream)
    assert queue_run.run(root, run_dir, time.time() + 60, queue, parallel=2)["reason"] == "complete"
    assert [item["status"] for item in queue_store.items(root)] == ["done", "done"], (
        stream.getvalue()
    )
    assert held.is_set() is overlapping
    report = job.read_json_object(run_dir / "report.json")
    assert report is not None and report["peak_overlap"] == 2
    build_jobs = [
        line
        for line in Ledger(ledger_path(repo)).lines()
        if isinstance(line, JobStart) and line.role == "build"
    ]
    assert {line.phase for line in build_jobs} == {"first", "second"}
    assert git(origin, "rev-parse", "main") == git(repo, "rev-parse", "main")


@pytest.mark.parametrize(
    "reason", ["store-failure", "no-quota", "post-merge-failed", "environment-failure"]
)
def test_shared_stop_drains_other_item(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    _, repo, origin = world(tmp_path)
    root = queued(repo, "first", "second", "later")
    run_dir = run_directory(root)
    started = Barrier(2)

    def item(
        self: queue_run.Runner,
        directory: Path,
        kind: str,
        slug: str,
        may_start: Callable[[], bool],
        gate: milestone.PhaseGate,
        cancelled: Callable[[], bool],
    ) -> milestone.MilestoneResult:
        assert slug != "later"
        started.wait(5)
        if slug == "first":
            if reason == "store-failure":
                raise StoreLockError("replica unavailable")
            return milestone.MilestoneResult(
                "stopped", "phase-failed" if reason == "environment-failure" else reason, slug
            )
        deadline = time.monotonic() + 5
        while not cancelled() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert cancelled()
        return milestone.MilestoneResult("stopped", "queue-stopped", slug)

    original_outcome = queue_run.Runner.outcome

    def outcome(
        self: queue_run.Runner, result: milestone.MilestoneResult, run_id: str, started_at: float
    ) -> JsonObject:
        fields = original_outcome(self, result, run_id, started_at)
        if result.reason == "phase-failed":
            fields["failure_signature"] = ["fixture"]
        return fields

    if reason == "environment-failure":
        with queue_store.transaction(root) as state:
            state.environment = {"run_id": run_dir.name, "signatures": [["fixture"]]}
    monkeypatch.setattr(queue_run.Runner, "item", item)
    monkeypatch.setattr(queue_run.Runner, "outcome", outcome)
    queue = driver(repo, runner(), MilestonePulls(repo, origin), FakeClock())
    assert queue_run.run(root, run_dir, 2000, queue, parallel=2)["reason"] == reason
    first, second, later = queue_store.items(root)
    assert [first["status"], second["status"], later["status"]] == ["pending"] * 3
    interrupted = second["result"]
    assert isinstance(interrupted, dict)
    assert (interrupted["outcome"], interrupted["reason"]) == ("interrupted", "queue-stopped")
    assert "result" not in later


def test_item_finished_after_shared_stop_keeps_its_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, origin = world(tmp_path)
    root = queued(repo, "first", "second")
    run_dir = run_directory(root)
    started = Barrier(2)
    first_stopped = Event()

    def item(
        self: queue_run.Runner,
        directory: Path,
        kind: str,
        slug: str,
        may_start: Callable[[], bool],
        gate: milestone.PhaseGate,
        cancelled: Callable[[], bool],
    ) -> milestone.MilestoneResult:
        started.wait(5)
        if slug == "first":
            first_stopped.set()
            return milestone.MilestoneResult("stopped", "no-quota", slug)
        assert first_stopped.wait(5)
        deadline = time.monotonic() + 5
        while not cancelled() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert cancelled()
        return milestone.MilestoneResult("ready", phase=slug)

    monkeypatch.setattr(queue_run.Runner, "item", item)
    queue = driver(repo, runner(), MilestonePulls(repo, origin), FakeClock())
    assert queue_run.run(root, run_dir, 2000, queue, parallel=2)["reason"] == "no-quota"
    first, second = queue_store.items(root)
    assert (first["status"], second["status"]) == ("pending", "done")
    recorded = second["result"]
    assert isinstance(recorded, dict) and recorded["outcome"] == "ready"


def test_second_item_exception_after_shared_stop_is_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, origin = world(tmp_path)
    root = queued(repo, "first", "second")
    run_dir = run_directory(root)
    started = Barrier(2)
    first_stopped = Event()

    def item(
        self: queue_run.Runner,
        directory: Path,
        kind: str,
        slug: str,
        may_start: Callable[[], bool],
        gate: milestone.PhaseGate,
        cancelled: Callable[[], bool],
    ) -> milestone.MilestoneResult:
        started.wait(5)
        if slug == "first":
            first_stopped.set()
            return milestone.MilestoneResult("stopped", "no-quota", slug)
        assert first_stopped.wait(5)
        raise StoreLockError("replica unavailable")

    monkeypatch.setattr(queue_run.Runner, "item", item)
    queue = driver(repo, runner(), MilestonePulls(repo, origin), FakeClock())
    assert queue_run.run(root, run_dir, 2000, queue, parallel=2)["reason"] == "store-failure"
    assert [entry["status"] for entry in queue_store.items(root)] == ["pending", "pending"]


def test_every_item_exception_is_kept_when_both_raise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, origin = world(tmp_path)
    root = queued(repo, "first", "second")
    started = Barrier(2)

    def item(
        self: queue_run.Runner,
        directory: Path,
        kind: str,
        slug: str,
        may_start: Callable[[], bool],
        gate: milestone.PhaseGate,
        cancelled: Callable[[], bool],
    ) -> milestone.MilestoneResult:
        started.wait(5)
        raise AssertionError(f"{slug} failed")

    monkeypatch.setattr(queue_run.Runner, "item", item)
    queue = driver(repo, runner(), MilestonePulls(repo, origin), FakeClock())
    with pytest.raises(AssertionError) as raised:
        queue_run.run(root, run_directory(root), 2000, queue, parallel=2)
    assert len(raised.value.__notes__) == 1
    text = "\n".join([str(raised.value), *raised.value.__notes__])
    assert "first failed" in text and "second failed" in text


def test_freed_slot_starts_next_item(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, repo, origin = world(tmp_path)
    root = queued(repo, "first", "second", "third")
    initial = Barrier(2)
    refill = Barrier(2)

    def item(
        self: queue_run.Runner,
        directory: Path,
        kind: str,
        slug: str,
        may_start: Callable[[], bool],
        gate: milestone.PhaseGate,
        cancelled: Callable[[], bool],
    ) -> milestone.MilestoneResult:
        if slug in {"first", "second"}:
            initial.wait(5)
        if slug == "third":
            assert [entry["status"] for entry in queue_store.items(root)] == [
                "done",
                "running",
                "running",
            ]
        if slug in {"second", "third"}:
            refill.wait(5)
        return milestone.MilestoneResult("ready", phase=slug)

    monkeypatch.setattr(queue_run.Runner, "item", item)
    queue = driver(repo, runner(), MilestonePulls(repo, origin), FakeClock())
    assert queue_run.run(root, run_directory(root), 2000, queue, parallel=2)["reason"] == "complete"
    assert [entry["status"] for entry in queue_store.items(root)] == ["done", "done", "done"]


def test_deadline_leaves_running_items_to_finish(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, origin = world(tmp_path)
    root = queued(repo, "first", "second", "later")
    clock = FakeClock()
    until = clock.time() + 10
    started = Barrier(2, action=lambda: clock.sleep(11))

    def item(
        self: queue_run.Runner,
        directory: Path,
        kind: str,
        slug: str,
        may_start: Callable[[], bool],
        gate: milestone.PhaseGate,
        cancelled: Callable[[], bool],
    ) -> milestone.MilestoneResult:
        assert slug != "later"
        started.wait(5)
        assert not may_start()
        assert not cancelled()
        return milestone.MilestoneResult("ready", phase=slug)

    monkeypatch.setattr(queue_run.Runner, "item", item)
    queue = driver(repo, runner(), MilestonePulls(repo, origin), clock)
    assert (
        queue_run.run(root, run_directory(root), until, queue, parallel=2)["reason"] == "stop-time"
    )
    assert [entry["status"] for entry in queue_store.items(root)] == ["done", "done", "pending"]


@pytest.mark.parametrize("cooperative", [True, False])
def test_cancel_interrupts_both_items(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cooperative: bool
) -> None:
    _, repo, origin = world(tmp_path)
    root = queued(repo, "first", "second")
    run_dir = run_directory(root)
    scheduler_id = get_ident()
    started = Barrier(3)
    release = Event()
    threads: list[Thread] = []

    def item(
        self: queue_run.Runner,
        directory: Path,
        kind: str,
        slug: str,
        may_start: Callable[[], bool],
        gate: milestone.PhaseGate,
        cancelled: Callable[[], bool],
    ) -> milestone.MilestoneResult:
        threads.append(current_thread())
        started.wait(5)
        if cooperative:
            self.sleep(60)
            pytest.fail("sleep ran past queue cancellation")
        assert release.wait(5)
        return milestone.MilestoneResult("ready", phase=slug)

    def interrupt() -> None:
        started.wait(5)
        signal.pthread_kill(scheduler_id, signal.SIGTERM)

    def cancel(signum: int, frame: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(queue_run.Runner, "item", item)
    if not cooperative:
        monkeypatch.setattr(queue_run, "_CANCEL_JOIN_SECONDS", 0)
    queue = replace(
        driver(repo, runner(), MilestonePulls(repo, origin), FakeClock()),
        sleep=time.sleep,
        clock=time.monotonic,
    )
    previous = signal.signal(signal.SIGTERM, cancel)
    sender = Thread(target=interrupt, daemon=True)
    sender.start()
    try:
        result = queue_run.run(root, run_dir, time.monotonic() + 60, queue, parallel=2)
        assert len(threads) == 2
        assert all(thread.daemon and thread.is_alive() != cooperative for thread in threads)
    finally:
        release.set()
        signal.signal(signal.SIGTERM, previous)
        sender.join(5)
        for thread in threads:
            thread.join(5)
    assert job.read_json_object(run_dir / "result.json") == result
    assert result["reason"] == "cancelled"
    report = job.read_json_object(run_dir / "report.json")
    assert report is not None and report["peak_overlap"] == 2
    for entry in queue_store.items(root):
        assert entry["status"] == "pending"
        recorded = entry["result"]
        assert isinstance(recorded, dict)
        assert (recorded["outcome"], recorded["reason"]) == ("interrupted", "cancelled")
