from __future__ import annotations

from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event

import pytest
from deliver_run_support import FakeRunner
from deliver_support import PHASE

from orchestra import cli
from orchestra.canon.workspace import Workspace
from orchestra.conductor.landing.merge_evidence import EvidenceSnapshot
from orchestra.conductor.landing.merge_request import (
    MergeRequestError,
    read_merge_request,
    write_merge_request,
)
from orchestra.stage.deliver import job
from orchestra.stage.ingest import Ingested
from tests.deliver.test_merge_loop_ci import behave, drive, evidence, evidence_source, repository


def test_request_is_head_specific_and_can_be_cancelled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, pull = repository(tmp_path)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    assert not drive(repo, pull, FakeRunner(behave)).blocked
    monkeypatch.setattr(job, "github_client", lambda root: pull)
    directory = job.log_directory(repo, PHASE)
    with pytest.raises(MergeRequestError, match="stale head"):
        job.change_merge_request(project, repo, PHASE, "e" * 40)
    assert read_merge_request(directory) is None
    job.change_merge_request(project, repo, PHASE, pull.head)
    assert read_merge_request(directory) == pull.head
    assert (
        cli.main(["deliver", "merge", PHASE, "--cwd", str(repo), "--cancel", "--head", "e" * 40])
        == 2
    )
    assert read_merge_request(directory) == pull.head
    job.change_merge_request(project, repo, PHASE, pull.head, cancel=True)
    assert read_merge_request(directory) is None
    write_merge_request(directory, "e" * 40)
    with pytest.raises(MergeRequestError, match="merge request is for"):
        job.change_merge_request(project, repo, PHASE, pull.head, cancel=True)
    assert read_merge_request(directory) == "e" * 40
    job.change_merge_request(project, repo, PHASE, pull.head)
    pull.head = "f" * 40
    assert drive(repo, pull, FakeRunner(behave)).blocked
    assert read_merge_request(directory) is None


def test_request_during_ci_is_left_for_the_active_driver(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, pull = repository(tmp_path)
    monkeypatch.setattr(job, "github_client", lambda root: pull)
    monkeypatch.setattr(
        "orchestra.stage.deliver.merge_loop.ingest_results", lambda *args: Ingested([], [])
    )

    def read(head: str) -> EvidenceSnapshot:
        directory = job.log_directory(repo, PHASE)
        if read_merge_request(directory) is None:
            job.change_merge_request(project, repo, PHASE, head)
            assert job.start_for_merge(Workspace.resolve(repo), repo, repo, PHASE) is None
            assert not pull.squashes
            return evidence(head, "pending")
        return evidence(head, "pass")

    evidence_source(monkeypatch, pull, read)
    assert not drive(repo, pull, FakeRunner(behave)).blocked
    assert pull.squashes == [pull.head]


@pytest.mark.parametrize("driver_ending", [False, True])
def test_request_after_run_ends_starts_a_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, driver_ending: bool
) -> None:
    _, repo, pull = repository(tmp_path)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    monkeypatch.setattr(job, "github_client", lambda root: pull)
    directory = job.log_directory(repo, PHASE)
    started = job.StartedDeliver("started", 1, directory / "run.log", directory / "worker.log")
    starts: list[str] = []
    ending = Event()
    release = Event()
    driver_lock = job.driver_lock
    lock_held = job._lock_held

    def start(workspace: Workspace, start_dir: Path, root: Path, phase: str) -> job.StartedDeliver:
        assert not lock_held(directory / job._DRIVER_LOCK)
        assert read_merge_request(directory) == pull.head
        starts.append(phase)
        return started

    @contextmanager
    def hold_while_ending(root: Path, phase: str) -> Generator[None]:
        with driver_lock(root, phase):
            yield
            ending.set()
            if driver_ending:
                assert release.wait(10)

    def observe_driver(path: Path) -> bool:
        held = lock_held(path)
        if path == directory / job._DRIVER_LOCK and held:
            release.set()
        return held

    monkeypatch.setattr(job, "start", start)
    monkeypatch.setattr(job, "driver_lock", hold_while_ending)
    monkeypatch.setattr(job, "_lock_held", observe_driver)
    with ThreadPoolExecutor(max_workers=1) as pool:
        previous = pool.submit(drive, repo, pull, FakeRunner(behave))
        try:
            assert ending.wait(10)
            if not driver_ending:
                assert not previous.result(timeout=10).blocked
            assert (
                cli.main(["deliver", "merge", PHASE, "--cwd", str(repo), "--head", pull.head]) == 0
            )
        finally:
            release.set()
        assert not previous.result(timeout=10).blocked
    assert starts == [PHASE]
    assert read_merge_request(directory) == pull.head
