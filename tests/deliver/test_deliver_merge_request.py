from __future__ import annotations

from pathlib import Path

import pytest
from deliver_run_support import FakeRunner
from deliver_support import PHASE

from orchestra.canon.workspace import Workspace
from orchestra.conductor.landing.merge_evidence import EvidenceSnapshot
from orchestra.conductor.landing.merge_request import MergeRequestError, read_merge_request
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
    job.change_merge_request(project, repo, PHASE, None)
    assert read_merge_request(directory) is None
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
        return evidence(head, "pass")

    evidence_source(monkeypatch, pull, read)
    assert not drive(repo, pull, FakeRunner(behave)).blocked
    assert pull.squashes == [pull.head]


def test_request_after_run_ends_starts_a_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, pull = repository(tmp_path)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    assert not drive(repo, pull, FakeRunner(behave)).blocked
    monkeypatch.setattr(job, "github_client", lambda root: pull)
    directory = job.log_directory(repo, PHASE)
    started = job.StartedDeliver("started", 1, directory / "run.log", directory / "worker.log")

    def start(workspace: Workspace, start_dir: Path, root: Path, phase: str) -> job.StartedDeliver:
        assert read_merge_request(directory) == pull.head
        return started

    monkeypatch.setattr(job, "start", start)
    job.change_merge_request(project, repo, PHASE, pull.head)
    assert job.start_for_merge(Workspace.resolve(repo), repo, repo, PHASE) is started
