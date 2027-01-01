"""Merge, sync, queue and finish waits follow the new timeout fields."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from pathlib import Path
from threading import Barrier, Event

import pytest
from deliver_run_support import FakeClock, FakeRunner
from deliver_support import git

from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents import AgentJob, AgentResult
from orchestra.conductor.landing import land
from orchestra.conductor.landing.github_pr import GitHubClient
from orchestra.conductor.landing.land import LandingResult
from orchestra.config.project_config import load_project_config
from orchestra.stage.deliver import milestone, queue_run
from tests.deliver.test_merge_loop_ci import (
    CONFIG,
    behave,
    drive,
    evidence,
    evidence_source,
    repository,
)
from tests.deliver.test_milestone_loop import MilestonePulls, runner
from tests.deliver.test_milestone_loop import world as queue_world
from tests.deliver.test_milestone_sync import CONFIG as SYNC_CONFIG
from tests.deliver.test_milestone_sync import diverge
from tests.deliver.test_milestone_sync import drive as drive_sync
from tests.deliver.test_milestone_sync import evidence as sync_evidence
from tests.deliver.test_milestone_sync import evidence_source as sync_evidence_source
from tests.deliver.test_milestone_sync import world as sync_world
from tests.deliver.test_queue_parallel import queued
from tests.deliver.test_queue_run import driver, run_directory


def _merge_config(job: int, merge: int | None = None, shutdown: int | None = None) -> str:
    text = CONFIG.replace("job_timeout_s = 10", f"job_timeout_s = {job}")
    if merge is not None:
        text = text.replace('merge = "human"\n', f'merge = "human"\nmerge_timeout_s = {merge}\n')
    if shutdown is not None:
        text += f"\n[queue]\nshutdown_timeout_s = {shutdown}\n"
    return text


def test_job_timeout_sets_every_wait(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "cfg"
    root.mkdir()
    (root / "orchestra.toml").write_text(
        '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n\n[deliver]\njob_timeout_s = 12\n',
        encoding="utf-8",
    )
    config = load_project_config(root)
    assert (config.deliver.job_timeout_s, config.merge_timeout_s, config.shutdown_timeout_s) == (
        12,
        12,
        12,
    )

    _, repo, pull = repository(tmp_path / "merge", _merge_config(8))
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pending"))
    clock = FakeClock()
    delivered = drive(repo, pull, FakeRunner(behave), clock)
    assert delivered.blocked
    assert clock.now - 1000.0 == 8

    repo, _origin, sync_pull = sync_world(tmp_path / "sync")
    _set_timeouts(repo, SYNC_CONFIG, job=6)
    sync_evidence_source(monkeypatch, sync_pull, lambda head: sync_evidence(head, "pending"))
    diverge(repo)
    clock = FakeClock()
    result = drive_sync(repo, sync_pull, clock=clock)
    assert result.state == "stopped"
    assert clock.now - 1000.0 == 6

    waited = _queue_wait(tmp_path / "queue", monkeypatch, job=1, shutdown=None)
    assert 0.8 <= waited <= 2.5

    assert _post_merge_wait(tmp_path / "post-merge", monkeypatch, _merge_config(8)) == 8


def test_merge_timeout_changes_only_merge_and_sync_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, pull = repository(tmp_path / "merge", _merge_config(10, merge=3))
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pending"))
    clock = FakeClock()
    delivered = drive(repo, pull, FakeRunner(behave), clock)
    assert delivered.blocked
    assert clock.now - 1000.0 == 3
    assert load_project_config(repo).deliver.job_timeout_s == 10

    repo, _origin, sync_pull = sync_world(tmp_path / "sync")
    _set_timeouts(repo, SYNC_CONFIG, job=10, merge=4)
    sync_evidence_source(monkeypatch, sync_pull, lambda head: sync_evidence(head, "pending"))
    diverge(repo)
    clock = FakeClock()
    result = drive_sync(repo, sync_pull, clock=clock)
    assert result.state == "stopped"
    assert clock.now - 1000.0 == 4

    waited = _queue_wait(tmp_path / "queue", monkeypatch, job=2, shutdown=None, merge=1)
    assert waited >= 1.5

    assert _post_merge_wait(tmp_path / "post-merge", monkeypatch, _merge_config(10, merge=3)) == 3


def test_shutdown_timeout_changes_only_the_queue_stop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    waited = _queue_wait(tmp_path, monkeypatch, job=5, shutdown=1)
    assert 0.8 <= waited <= 2.5

    _, repo, pull = repository(tmp_path / "merge", _merge_config(7, shutdown=1))
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pending"))
    clock = FakeClock()
    delivered = drive(repo, pull, FakeRunner(behave), clock)
    assert delivered.blocked
    assert clock.now - 1000.0 == 7

    assert _post_merge_wait(tmp_path / "post-merge", monkeypatch, _merge_config(7, shutdown=1)) == 7


def test_finish_and_agent_jobs_keep_job_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, pull = repository(tmp_path, _merge_config(9, merge=2))
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    seen: dict[str, int] = {}

    original_land = land.land_phase

    def land_phase(
        workspace: Workspace,
        phase: str,
        work: Path,
        client: GitHubClient,
        *,
        base: str,
        remote: str,
        poll_interval_s: float,
        timeout_s: float,
        draft: bool = False,
        blocker_summary: str = "",
        contract_deviations: Sequence[str] = (),
        wait_for_ci: bool = True,
        visual_log: Path | None = None,
    ) -> LandingResult:
        seen["finish"] = int(timeout_s)
        return original_land(
            workspace,
            phase,
            work,
            client,
            base=base,
            remote=remote,
            poll_interval_s=poll_interval_s,
            timeout_s=timeout_s,
            draft=draft,
            blocker_summary=blocker_summary,
            contract_deviations=contract_deviations,
            wait_for_ci=wait_for_ci,
            visual_log=visual_log,
        )

    monkeypatch.setattr(land, "land_phase", land_phase)
    adapter = FakeRunner(behave)
    timeouts: list[int] = []
    original = adapter.run

    def capture(job: AgentJob) -> AgentResult:
        timeouts.append(job.timeout_s)
        return original(job)

    adapter.run = capture
    delivered = drive(repo, pull, adapter)
    assert not delivered.blocked
    assert seen["finish"] == 9
    assert load_project_config(repo).merge_timeout_s == 2
    assert timeouts
    assert set(timeouts) == {9}


def _ingested() -> object:
    from orchestra.stage.ingest import Ingested

    return Ingested([], [])


def _post_merge_wait(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, config: str) -> float:
    _, repo, pull = repository(tmp_path, config)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    monkeypatch.setattr(
        "orchestra.stage.deliver.merge_loop.ingest_results", lambda *args: _ingested()
    )
    assert not drive(repo, pull, FakeRunner(behave)).blocked
    pull.merged = True

    def pending(workflow: str, commit: str) -> tuple[object, ...]:
        from orchestra.tools.github import GitHubRun

        return (GitHubRun(42, "in_progress", None),)

    monkeypatch.setattr(pull, "workflow_runs", pending)
    clock = FakeClock()
    delivered = drive(repo, pull, FakeRunner(behave), clock)
    assert delivered.blocked
    assert "post-merge workflow timed out" in delivered.blocker
    return clock.now - 1000.0


def _set_timeouts(
    repo: Path, base: str, *, job: int, merge: int | None = None, shutdown: int | None = None
) -> None:
    _ = base
    text = (repo / "orchestra.toml").read_text(encoding="utf-8")
    text = text.replace("job_timeout_s = 10", f"job_timeout_s = {job}")
    if merge is not None:
        text = text.replace(
            'adapter = "github-pr"\n', f'adapter = "github-pr"\nmerge_timeout_s = {merge}\n'
        )
    if shutdown is not None:
        text += f"\n[queue]\nshutdown_timeout_s = {shutdown}\n"
    (repo / "orchestra.toml").write_text(text, encoding="utf-8")
    git(repo, "add", "orchestra.toml")
    git(repo, "commit", "-qm", "timeouts")


def _queue_wait(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    job: int,
    shutdown: int | None,
    merge: int | None = None,
) -> float:
    _, repo, origin = queue_world(tmp_path)
    current = (repo / "orchestra.toml").read_text(encoding="utf-8")
    current = current.replace("job_timeout_s = 10", f"job_timeout_s = {job}")
    if merge is not None:
        current = current.replace(
            'adapter = "github-pr"\n', f'adapter = "github-pr"\nmerge_timeout_s = {merge}\n'
        )
    if shutdown is not None:
        current += f"\n[queue]\nshutdown_timeout_s = {shutdown}\n"
    (repo / "orchestra.toml").write_text(current, encoding="utf-8")
    git(repo, "add", "orchestra.toml")
    git(repo, "commit", "-qm", "queue timeouts")
    root = queued(repo, "first", "second")
    started = Barrier(2)
    release = Event()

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
            return milestone.MilestoneResult(
                "stopped", reason="store-failure", phase=slug, detail="store"
            )
        release.wait(10)
        return milestone.MilestoneResult("ready", phase=slug)

    monkeypatch.setattr(queue_run.Runner, "item", item)
    queue = driver(repo, runner(), MilestonePulls(repo, origin), FakeClock())
    began = time.monotonic()
    queue_run.run(root, run_directory(root), time.time() + 30, queue, parallel=2)
    waited = time.monotonic() - began
    release.set()
    return waited
