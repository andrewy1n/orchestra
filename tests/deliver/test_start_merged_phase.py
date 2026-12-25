"""`deliver start` on a phase whose pull request is merged makes no branch and no worktree."""

from __future__ import annotations

import functools
import os
import signal
import subprocess
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest
from deliver_run_support import FakeRunner
from deliver_support import PHASE, git

from orchestra import cli
from orchestra.canon.project import Project
from orchestra.canon.workspace import Workspace
from orchestra.stage import deliver
from orchestra.stage.deliver import job, worker
from orchestra.stage.deliver.progress import log_directory
from orchestra.stage.ingest import Ingested
from orchestra.tools import CliTool, ProcessHandle, pinned_code
from tests.deliver.test_merge_loop_ci import (
    CONFIG,
    Pull,
    behave,
    drive,
    evidence,
    evidence_source,
    repository,
)

Launch = Callable[..., ProcessHandle]


def _export_nothing(repo: Path, destination: Path) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    return destination


@pytest.fixture(autouse=True)
def _unbound_job_without_a_code_export(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pinned_code, "export", _export_nothing)
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)


class Merged:
    def __init__(self, project: Project, repo: Path, pull: Pull) -> None:
        self.project = project
        self.repo = repo
        self.pull = pull

    @property
    def workspace(self) -> Workspace:
        return Workspace.resolve(self.repo)

    @property
    def marker(self) -> Path:
        sha = self.pull.merge_commit_sha(7)
        return log_directory(self.repo, PHASE) / f"post-merge-{sha}"

    def branches(self) -> str:
        return git(self.repo, "branch", "--list", f"phase/{PHASE}")

    def worktree(self) -> Path:
        return self.repo / ".worktrees" / PHASE

    def start(self) -> job.StartedDeliver:
        return job.start(self.workspace, self.repo, self.repo, PHASE)


def _finished_process() -> ProcessHandle:
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return ProcessHandle(process)


@pytest.fixture
def merged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Merged:
    project, repo, pull = repository(tmp_path, CONFIG)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    monkeypatch.setattr(
        "orchestra.stage.deliver.merge_loop.ingest_results", lambda *args: Ingested([], [])
    )
    monkeypatch.setattr(job, "github_client", lambda root: pull)
    assert not drive(repo, pull, FakeRunner(behave)).blocked
    pull.merged = True
    return Merged(project, repo, pull)


def _closed(merged: Merged) -> None:
    assert not drive(merged.repo, merged.pull, FakeRunner(behave)).blocked
    assert merged.marker.is_file()
    assert merged.project.resolve("score:phase", PHASE)["lifecycle_state"] == "done"
    assert merged.branches() == ""
    assert not merged.worktree().exists()


def _launch_in_process(monkeypatch: pytest.MonkeyPatch, pull: Pull) -> list[Sequence[str]]:
    launched: list[Sequence[str]] = []

    def launch(
        self: CliTool, argv: Sequence[str], *, pass_fds: Sequence[int] = (), **_: object
    ) -> ProcessHandle:
        launched.append(argv)
        run_dir, driver_fd, worker_fd = argv[-3:]
        previous = signal.getsignal(signal.SIGTERM)
        try:
            worker.run(Path(run_dir), os.dup(int(driver_fd)), os.dup(int(worker_fd)))
        finally:
            signal.signal(signal.SIGTERM, previous)
        return _finished_process()

    monkeypatch.setattr(
        deliver, "deliver", functools.partial(deliver.deliver, client_for=lambda root: pull)
    )
    monkeypatch.setattr(CliTool, "start_process", launch)
    return launched


def _launch_nothing(monkeypatch: pytest.MonkeyPatch) -> list[Sequence[str]]:
    launched: list[Sequence[str]] = []

    def launch(
        self: CliTool, argv: Sequence[str], *, pass_fds: Sequence[int] = (), **_: object
    ) -> ProcessHandle:
        launched.append(argv)
        job.write_json(Path(argv[-3]) / "ready.json", {"worker_pid": os.getpid()})
        return _finished_process()

    monkeypatch.setattr(CliTool, "start_process", launch)
    return launched


def test_an_open_step_after_the_merge_runs_detached_without_a_branch_or_worktree(
    merged: Merged, monkeypatch: pytest.MonkeyPatch
) -> None:
    _closed(merged)
    merged.marker.unlink()
    launched = _launch_in_process(monkeypatch, merged.pull)

    started = merged.start()

    assert len(launched) == 1
    assert merged.branches() == ""
    assert not merged.worktree().exists()
    polled = job.poll(merged.repo, PHASE, run_id=started.run_id, wait_s=0)
    assert (polled["state"], polled["exit_code"]) == (job.DONE, 0)
    assert merged.marker.is_file()


def test_a_merged_phase_that_is_not_closed_closes_in_the_detached_run(
    merged: Merged, monkeypatch: pytest.MonkeyPatch
) -> None:
    launched = _launch_in_process(monkeypatch, merged.pull)

    started = merged.start()

    assert len(launched) == 1
    polled = job.poll(merged.repo, PHASE, run_id=started.run_id, wait_s=0)
    assert (polled["state"], polled["exit_code"]) == (job.DONE, 0)
    assert merged.project.resolve("score:phase", PHASE)["lifecycle_state"] == "done"
    assert merged.marker.is_file()
    assert merged.branches() == ""
    assert not merged.worktree().exists()


def test_a_merged_phase_with_no_open_step_is_refused_without_a_branch_or_worktree(
    merged: Merged, monkeypatch: pytest.MonkeyPatch
) -> None:
    _closed(merged)
    launched = _launch_nothing(monkeypatch)

    with pytest.raises(job.AlreadyMerged, match="merged"):
        merged.start()

    assert launched == []
    assert merged.branches() == ""
    assert not merged.worktree().exists()


def test_the_command_refuses_a_merged_phase_with_exit_code_one(
    merged: Merged, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _closed(merged)
    launched = _launch_nothing(monkeypatch)
    monkeypatch.chdir(merged.repo)

    assert cli.main(["deliver", "start", PHASE]) == 1

    assert "merged" in capsys.readouterr().err
    assert launched == []
    assert merged.branches() == ""
    assert not merged.worktree().exists()


def test_a_phase_whose_pull_request_is_open_starts_as_before(
    merged: Merged, monkeypatch: pytest.MonkeyPatch
) -> None:
    merged.pull.merged = False
    launched = _launch_nothing(monkeypatch)

    started = merged.start()

    assert len(launched) == 1
    assert started.pid == os.getpid()
    assert merged.worktree().is_dir()
    assert merged.branches() != ""
