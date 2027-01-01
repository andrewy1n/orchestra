"""Saved operational settings for deliver run, start, respond and resume."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from deliver_run_support import PHASE_CHECKS, FakeClock, FakeRunner
from deliver_support import PHASE, git, make_world

from orchestra.canon.workspace import Workspace
from orchestra.config.project_config import ProjectConfigError
from orchestra.stage.deliver import deliver, preflight, prepare_run
from orchestra.stage.deliver.context import Run
from orchestra.stage.deliver.progress import log_directory
from orchestra.stage.deliver.saved_settings import load_saved, settings_path
from orchestra.views.cli import architecture_context, render_brief
from tests.deliver.test_merge_loop_ci import (
    CONFIG,
    behave,
    drive,
    evidence,
    evidence_source,
    repository,
)

LAND_NONE = '\n[land]\nadapter = "none"\n'


def _phase_config(extra: str = "") -> str:
    return PHASE_CHECKS + extra + LAND_NONE


def _worktree(repo: Path) -> Path:
    return repo / ".worktrees" / PHASE


def _prepare(repo: Path, *, refresh: bool = False) -> Run:
    return prepare_run(
        Workspace.resolve(repo),
        repo,
        PHASE,
        stream=io.StringIO(),
        render_brief=render_brief,
        architecture_context=architecture_context,
        adapter_for=lambda spec: FakeRunner(),
        refresh_settings=refresh,
    )


def test_first_run_saves_operational_settings_and_resume_reuses_them(tmp_path: Path) -> None:
    _, repo = make_world(
        tmp_path,
        config=_phase_config().replace(
            "poll_interval_s = 1", "poll_interval_s = 1\njob_timeout_s = 11\nfix_retries = 1"
        ),
    )
    _prepare(repo)
    saved = load_saved(repo, PHASE)
    assert saved is not None
    assert saved.job_timeout_s == 11
    assert saved.fix_retries == 1
    path = settings_path(repo, PHASE)
    assert path == log_directory(repo, PHASE) / "settings.json"
    first_id = saved.save_id

    worktree = _worktree(repo)
    text = (worktree / "orchestra.toml").read_text(encoding="utf-8")
    (worktree / "orchestra.toml").write_text(
        text.replace("job_timeout_s = 11", 'job_timeout_s = 22\nsandbox = "off"'),
        encoding="utf-8",
    )
    resumed = _prepare(repo)
    assert resumed.settings.job_timeout_s == 11
    assert resumed.settings.sandbox == "off"
    again = load_saved(repo, PHASE)
    assert again is not None and again.save_id == first_id


def test_refresh_settings_replaces_the_saved_file(tmp_path: Path) -> None:
    _, repo = make_world(
        tmp_path,
        config=_phase_config().replace(
            "poll_interval_s = 1", "poll_interval_s = 1\njob_timeout_s = 11"
        ),
    )
    _prepare(repo)
    worktree = _worktree(repo)
    text = (worktree / "orchestra.toml").read_text(encoding="utf-8")
    (worktree / "orchestra.toml").write_text(
        text.replace("job_timeout_s = 11", "job_timeout_s = 33"), encoding="utf-8"
    )
    run = _prepare(repo, refresh=True)
    assert run.settings.job_timeout_s == 33
    saved = load_saved(repo, PHASE)
    assert saved is not None and saved.job_timeout_s == 33


def test_refused_preflight_saves_nothing(tmp_path: Path) -> None:
    _, repo = make_world(tmp_path, blueprint=False, config=_phase_config())
    with pytest.raises(preflight.Refused):
        _prepare(repo)
    assert not settings_path(repo, PHASE).exists()


def test_corrupt_saved_file_refuses_and_names_refresh(tmp_path: Path) -> None:
    _, repo = make_world(tmp_path, config=_phase_config())
    _prepare(repo)
    settings_path(repo, PHASE).write_text("{", encoding="utf-8")
    with pytest.raises(preflight.Refused, match="--refresh-settings"):
        _prepare(repo)
    _prepare(repo, refresh=True)
    saved = load_saved(repo, PHASE)
    assert saved is not None


def test_failed_refresh_keeps_the_previous_saved_file(tmp_path: Path) -> None:
    _, repo = make_world(
        tmp_path,
        config=_phase_config().replace(
            "poll_interval_s = 1", "poll_interval_s = 1\njob_timeout_s = 11"
        ),
    )
    _prepare(repo)
    before = settings_path(repo, PHASE).read_text(encoding="utf-8")
    (_worktree(repo) / "orchestra.toml").write_text("[deliver\n", encoding="utf-8")
    with pytest.raises(ProjectConfigError, match="invalid TOML"):
        _prepare(repo, refresh=True)
    assert settings_path(repo, PHASE).read_text(encoding="utf-8") == before


def test_merged_resume_without_saved_file_uses_landing_head_and_saves_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, pull = repository(tmp_path, CONFIG)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    monkeypatch.setattr(
        "orchestra.stage.deliver.merge_loop.ingest_results", lambda *args: _ingested()
    )
    assert not drive(repo, pull, FakeRunner(behave)).blocked
    path = settings_path(repo, PHASE)
    assert path.is_file()
    path.unlink()
    pull.merged = True
    text = (repo / "orchestra.toml").read_text(encoding="utf-8")
    (repo / "orchestra.toml").write_text(
        text.replace("job_timeout_s = 10", "job_timeout_s = 44").replace(
            'merge = "human"\n', 'merge = "human"\nmerge_timeout_s = 1\n'
        ),
        encoding="utf-8",
    )

    def pending(workflow: str, commit: str) -> tuple[object, ...]:
        from orchestra.tools.github import GitHubRun

        return (GitHubRun(42, "in_progress", None),)

    monkeypatch.setattr(pull, "workflow_runs", pending)
    clock = FakeClock()
    delivered = drive(repo, pull, FakeRunner(behave), clock)
    assert delivered.blocked
    assert "post-merge workflow timed out" in delivered.blocker
    assert clock.now - 1000.0 == 10
    assert not path.exists()
    _ = project


def test_merged_resume_reuses_saved_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, pull = repository(tmp_path, CONFIG)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    monkeypatch.setattr(
        "orchestra.stage.deliver.merge_loop.ingest_results", lambda *args: _ingested()
    )
    _prepare(repo)
    saved = load_saved(repo, PHASE)
    assert saved is not None and saved.job_timeout_s == 10
    worktree = repo / ".worktrees" / PHASE
    text = (worktree / "orchestra.toml").read_text(encoding="utf-8")
    (worktree / "orchestra.toml").write_text(
        text.replace("job_timeout_s = 10", "job_timeout_s = 3").replace(
            'merge = "human"\n', 'merge = "human"\nmerge_timeout_s = 1\n'
        ),
        encoding="utf-8",
    )
    git(worktree, "add", "orchestra.toml")
    git(worktree, "commit", "-qm", "later timeouts")
    assert not drive(repo, pull, FakeRunner(behave)).blocked
    pull.merged = True

    def pending(workflow: str, commit: str) -> tuple[object, ...]:
        from orchestra.tools.github import GitHubRun

        return (GitHubRun(42, "in_progress", None),)

    monkeypatch.setattr(pull, "workflow_runs", pending)
    clock = FakeClock()
    delivered = drive(repo, pull, FakeRunner(behave), clock)
    assert delivered.blocked
    assert clock.now - 1000.0 == 10
    saved = load_saved(repo, PHASE)
    assert saved is not None and saved.job_timeout_s == 10
    _ = project


def test_refresh_on_merged_phase_survives_a_later_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, pull = repository(tmp_path, CONFIG.replace("job_timeout_s = 10", "job_timeout_s = 4"))
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    monkeypatch.setattr(
        "orchestra.stage.deliver.merge_loop.ingest_results", lambda *args: _ingested()
    )
    _prepare(repo)
    saved = load_saved(repo, PHASE)
    assert saved is not None and saved.job_timeout_s == 4
    worktree = _worktree(repo)
    text = (worktree / "orchestra.toml").read_text(encoding="utf-8")
    (worktree / "orchestra.toml").write_text(
        text.replace("job_timeout_s = 4", "job_timeout_s = 2"), encoding="utf-8"
    )
    git(worktree, "add", "orchestra.toml")
    git(worktree, "commit", "-qm", "later timeout")
    assert not drive(repo, pull, FakeRunner(behave)).blocked
    pull.merged = True
    assert not drive(repo, pull, FakeRunner(behave)).blocked
    marker = log_directory(repo, PHASE) / f"post-merge-{pull.merge_commit_sha(7)}"
    assert marker.is_file()
    marker.unlink()

    def pending(workflow: str, commit: str) -> tuple[object, ...]:
        from orchestra.tools.github import GitHubRun

        return (GitHubRun(42, "in_progress", None),)

    monkeypatch.setattr(pull, "workflow_runs", pending)
    clock = FakeClock()
    delivered = deliver(
        Workspace.resolve(repo),
        repo,
        PHASE,
        cwd=repo,
        stream=io.StringIO(),
        render_brief=render_brief,
        architecture_context=architecture_context,
        adapter_for=lambda spec: FakeRunner(behave),
        client_for=lambda root: pull,
        clock=clock.time,
        sleep=clock.sleep,
        refresh_settings=True,
    )
    assert delivered.blocked
    assert clock.now - 1000.0 == 2
    saved = load_saved(repo, PHASE)
    assert saved is not None and saved.job_timeout_s == 2
    clock = FakeClock()
    resumed = drive(repo, pull, FakeRunner(behave), clock)
    assert resumed.blocked
    saved = load_saved(repo, PHASE)
    assert saved is not None and saved.job_timeout_s == 2
    assert clock.now - 1000.0 == 2


def test_start_records_refresh_and_digest_and_crash_restart_repeats_only_when_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from orchestra import cli
    from orchestra.stage.deliver import job
    from orchestra.stage.deliver.saved_settings import digest_saved

    _, repo = make_world(tmp_path, config=_phase_config())
    log_dir = log_directory(repo, PHASE)
    run_dir = log_dir / "runs" / "dead-run"
    run_dir.mkdir(parents=True)
    digest = digest_saved(repo, PHASE)
    (run_dir / "request.json").write_text(
        json.dumps(
            {
                "prefer": [],
                "exclude": [],
                "runner": None,
                "refresh_settings": True,
                "settings_digest": digest,
            }
        ),
        encoding="utf-8",
    )
    (log_dir / "latest.json").write_text(json.dumps({"run_id": "dead-run"}), encoding="utf-8")
    monkeypatch.chdir(repo)
    captured: list[bool] = []

    def fake_start(*_args: object, refresh_settings: bool = False, **_kwargs: object) -> object:
        captured.append(refresh_settings)
        raise RuntimeError("restart refused")

    monkeypatch.setattr(job, "start", fake_start)
    assert cli.main(["deliver", "poll", PHASE, "--wait", "1"]) == 2
    assert captured == [True]

    captured.clear()
    _prepare(repo)
    assert cli.main(["deliver", "poll", PHASE, "--wait", "1"]) == 2
    assert captured == [False]


def test_request_without_new_fields_does_not_refresh(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from orchestra import cli
    from orchestra.stage.deliver import job

    _, repo = make_world(tmp_path, config=_phase_config())
    log_dir = log_directory(repo, PHASE)
    run_dir = log_dir / "runs" / "dead-run"
    run_dir.mkdir(parents=True)
    (run_dir / "request.json").write_text(
        json.dumps({"prefer": [], "exclude": [], "runner": None}),
        encoding="utf-8",
    )
    (log_dir / "latest.json").write_text(json.dumps({"run_id": "dead-run"}), encoding="utf-8")
    monkeypatch.chdir(repo)
    captured: list[bool] = []

    def fake_start(*_args: object, refresh_settings: bool = False, **_kwargs: object) -> object:
        captured.append(refresh_settings)
        raise RuntimeError("restart refused")

    monkeypatch.setattr(job, "start", fake_start)
    assert cli.main(["deliver", "poll", PHASE, "--wait", "1"]) == 2
    assert captured == [False]


def test_start_passes_refresh_settings_to_the_worker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from orchestra.stage.deliver import job
    from orchestra.tools import CliTool, ProcessHandle, pinned_code

    _, repo = make_world(tmp_path, config=_phase_config())

    def export_nothing(_repo: Path, destination: Path) -> Path:
        destination.mkdir(parents=True, exist_ok=True)
        return destination

    def launch(self: CliTool, argv: object, *, pass_fds: object = (), **_: object) -> ProcessHandle:
        process = subprocess.Popen([sys.executable, "-c", "pass"])
        process.wait()
        run_dir = Path(str(argv[-3]))  # type: ignore[index]
        job.write_json(run_dir / "ready.json", {"worker_pid": os.getpid()})
        return ProcessHandle(process)

    monkeypatch.setattr(pinned_code, "export", export_nothing)
    monkeypatch.setattr(CliTool, "start_process", launch)
    started = job.start(Workspace.resolve(repo), repo, repo, PHASE, refresh_settings=True)
    request = json.loads(
        (log_directory(repo, PHASE) / "runs" / started.run_id / "request.json").read_text()
    )
    assert request["refresh_settings"] is True
    assert "settings_digest" in request


def _ingested() -> object:
    from orchestra.stage.ingest import Ingested

    return Ingested([], [])
