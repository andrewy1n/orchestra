from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import IO

import pytest
from deliver_run_support import PHASE_CHECKS, REVIEW_PASS
from deliver_support import PHASE, git, make_world

from orchestra import cli
from orchestra.stage import deliver
from orchestra.stage.deliver import job
from orchestra.stage.deliver.job import StartedDeliver
from orchestra.stage.deliver.routing import RunnerFlags
from orchestra.tools import ProcessHandle
from orchestra.tools.pinned_code import PIN_ENV

_LAND_NONE = '\n[land]\nadapter = "none"\n'
_HEADINGS = ("Landed", "Deviations", "Provides", "Deferred", "Met exit criteria")
_OUTCOME = "## Outcome\n\n" + "".join(f"### {name}\n\n- none\n\n" for name in _HEADINGS)


def _install_fake_claude(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    claude = bin_dir / "claude"
    claude.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
    claude.chmod(claude.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ.get('PATH', '')}")


def _world(tmp_path: Path, *, package: bool = True, checks: str = PHASE_CHECKS) -> Path:
    _, repo = make_world(tmp_path, config=checks + _LAND_NONE)
    if package:
        shutil.copytree(
            Path(cli.__file__).parent,
            repo / "orchestra",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "package")
    return repo


def test_start_names_git_error_and_starts_no_worker_when_export_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _world(tmp_path, package=False)
    monkeypatch.chdir(repo)
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)

    def unexpected_launch(*_args: object, **_kwargs: object) -> ProcessHandle:
        pytest.fail("delivery tried to launch a worker after the archive failed")

    monkeypatch.setattr(job.CliTool, "start_process", unexpected_launch)

    assert cli.main(["deliver", "start", PHASE]) == 2

    error = capsys.readouterr().err
    assert "git archive" in error
    assert "pathspec 'orchestra' did not match any files" in error


def _claude_script(*, build_body: str = "(tree / 'a.txt').write_text('a')\n") -> str:
    return (
        "import json, pathlib, sys\n"
        "prompt = sys.stdin.read()\n"
        "tree = pathlib.Path.cwd()\n"
        "reply = 'done'\n"
        "if 'phase-end reviewer' in prompt:\n"
        f"    reply = {REVIEW_PASS!r}\n"
        "elif prompt.startswith('# Write the Outcome'):\n"
        f"    reply = {_OUTCOME!r}\n"
        "else:\n"
        f"    {build_body}"
        "print(json.dumps({'type': 'result', 'is_error': False, 'result': reply, 'usage': {}}))\n"
    )


def test_detached_deliver_completes_ready_and_reports_events(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    worker = "orchestra/conductor/verification/levels/worker.py"
    changed_worker = "raise RuntimeError('worker from the phase checkout')"
    checks = PHASE_CHECKS.replace(
        "test ! -e BROKEN",
        f"test -z \\\"${{{PIN_ENV}+set}}\\\" && grep -q 'worker from the phase checkout' {worker}",
    )
    repo = _world(tmp_path, checks=checks)
    _install_fake_claude(
        tmp_path,
        monkeypatch,
        _claude_script(build_body=f"(tree / {worker!r}).write_text({changed_worker!r})\n"),
    )
    monkeypatch.chdir(repo)
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)

    assert cli.main(["deliver", "start", PHASE]) == 0
    started = json.loads(capsys.readouterr().out)
    assert started["op"] == "deliver-start"
    assert started["phase"] == PHASE
    assert isinstance(started["pid"], int)
    assert Path(started["worker_log"]).is_file()

    assert cli.main(["deliver", "poll", PHASE, "--wait", "20"]) == 0
    polled = json.loads(capsys.readouterr().out)
    assert polled["op"] == "deliver-poll"
    assert polled["run_id"] == started["run_id"]
    assert polled["state"] == "done"
    assert polled["reason"] == "completed"
    assert polled["ok"] is True
    assert polled["result"] == "ready"
    assert polled["recent_events"]


def test_detached_deliver_reports_draft_on_blocker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _world(tmp_path)
    _install_fake_claude(
        tmp_path,
        monkeypatch,
        _claude_script(build_body="reply = 'BLOCKED a: R1 cannot hold'\n"),
    )
    monkeypatch.chdir(repo)
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)

    assert cli.main(["deliver", "start", PHASE]) == 0
    capsys.readouterr()

    assert cli.main(["deliver", "poll", PHASE, "--wait", "20"]) == 1
    polled = json.loads(capsys.readouterr().out)
    assert polled["state"] == "done"
    assert polled["reason"] == "completed"
    assert polled["ok"] is False
    assert polled["result"] == "draft"
    assert "R1 cannot hold" in polled["blocker"]


def test_active_worker_locks_phase_and_can_be_polled_cancelled_and_resumed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _world(tmp_path)
    checked_out = repo / ".worktrees" / f"{PHASE}--a" / "base.txt"
    _install_fake_claude(
        tmp_path,
        monkeypatch,
        "import time\ntime.sleep(30)\n",
    )
    monkeypatch.chdir(repo)
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)

    assert cli.main(["deliver", "start", PHASE]) == 0
    started = json.loads(capsys.readouterr().out)
    deadline = time.monotonic() + 20
    while not checked_out.exists() and time.monotonic() < deadline:
        time.sleep(0.05)

    assert cli.main(["deliver", "poll", PHASE]) == 3
    running = json.loads(capsys.readouterr().out)
    assert running["state"] == "running"
    assert running["pid"] == started["pid"]

    assert cli.main(["deliver", "start", PHASE]) == 2
    assert "already active" in capsys.readouterr().err

    assert cli.main(["deliver", "run", PHASE]) == 2
    assert "already active" in capsys.readouterr().err

    assert cli.main(["deliver", "respond", PHASE]) == 2
    assert "already active" in capsys.readouterr().err

    assert cli.main(["deliver", "cancel", PHASE]) == 0
    cancelled = json.loads(capsys.readouterr().out)
    assert cancelled["op"] == "deliver-cancel"
    assert cancelled["state"] in ("requested", "completed")

    assert cli.main(["deliver", "poll", PHASE, "--wait", "10"]) == 2
    after_cancel = json.loads(capsys.readouterr().out)
    assert after_cancel["state"] == "done"
    assert after_cancel["reason"] == "cancelled"
    assert after_cancel["ok"] is False

    assert cli.main(["deliver", "cancel", PHASE]) == 0
    again = json.loads(capsys.readouterr().out)
    assert again["state"] == "completed"

    _install_fake_claude(tmp_path, monkeypatch, _claude_script())
    assert cli.main(["deliver", "start", PHASE]) == 0
    capsys.readouterr()
    assert cli.main(["deliver", "poll", PHASE, "--wait", "20"]) == 0
    resumed = json.loads(capsys.readouterr().out)
    assert resumed["result"] == "ready"


class _SilentWorker:
    def __init__(self, repo: Path) -> None:
        _ = repo

    def start_process(
        self,
        argv: Sequence[str],
        *,
        cwd: Path | None = None,
        env: Mapping[str, str] | None = None,
        stdout: int | IO[bytes] | None = None,
        pass_fds: Sequence[int] = (),
    ) -> ProcessHandle:
        _ = argv
        return ProcessHandle(
            subprocess.Popen(
                [sys.executable, "-c", "import time; time.sleep(30)"],
                cwd=cwd,
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=subprocess.STDOUT,
                start_new_session=True,
                pass_fds=tuple(pass_fds),
            )
        )


def test_start_stops_a_worker_that_never_reports_ready_and_releases_the_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _world(tmp_path)
    monkeypatch.chdir(repo)
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)
    monkeypatch.setattr(job, "CliTool", _SilentWorker)
    monkeypatch.setattr(job, "READY_TIMEOUT_SECONDS", 0.2)

    assert cli.main(["deliver", "start", PHASE]) == 2
    assert "failed to start" in capsys.readouterr().err

    lock = deliver.log_directory(repo, PHASE) / "driver.lock"
    assert not job._lock_held(lock)
    assert cli.main(["deliver", "poll", PHASE]) == 2
    assert "no detached deliver run" in capsys.readouterr().err


def test_poll_reports_crashed_when_lock_is_free_without_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _world(tmp_path)
    log_dir = deliver.log_directory(repo, PHASE)
    run_dir = log_dir / "runs" / "dead-run"
    run_dir.mkdir(parents=True)
    (log_dir / "latest.json").write_text(json.dumps({"run_id": "dead-run"}), encoding="utf-8")
    monkeypatch.chdir(repo)

    assert cli.main(["deliver", "poll", PHASE]) == 2
    polled = json.loads(capsys.readouterr().out)
    assert polled["state"] == "done"
    assert polled["reason"] == "crashed"
    assert polled["ok"] is False


def test_poll_with_wait_starts_a_crashed_run_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _world(tmp_path)
    log_dir = deliver.log_directory(repo, PHASE)
    run_dir = log_dir / "runs" / "dead-run"
    run_dir.mkdir(parents=True)
    (run_dir / "request.json").write_text(
        json.dumps({"prefer": [], "exclude": [], "runner": None}),
        encoding="utf-8",
    )
    (log_dir / "latest.json").write_text(json.dumps({"run_id": "dead-run"}), encoding="utf-8")
    monkeypatch.chdir(repo)
    started: list[str] = []

    def fake_start(*_args: object, **_kwargs: object) -> object:
        started.append("again")
        raise RuntimeError("restart refused")

    monkeypatch.setattr(job, "start", fake_start)

    assert cli.main(["deliver", "poll", PHASE, "--wait", "1"]) == 2
    assert started == ["again"]
    assert "restart refused" in capsys.readouterr().err


def test_poll_with_wait_restarts_with_the_crashed_runner_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _world(tmp_path)
    log_dir = deliver.log_directory(repo, PHASE)
    run_dir = log_dir / "runs" / "dead-run"
    run_dir.mkdir(parents=True)
    (run_dir / "request.json").write_text(
        json.dumps(
            {
                "prefer": ["claude-cli"],
                "exclude": ["spare"],
                "runner": "claude-cli",
            }
        ),
        encoding="utf-8",
    )
    (log_dir / "latest.json").write_text(json.dumps({"run_id": "dead-run"}), encoding="utf-8")
    monkeypatch.chdir(repo)
    captured: list[RunnerFlags] = []

    def fake_start(*_args: object, flags: RunnerFlags, **_kwargs: object) -> StartedDeliver:
        captured.append(flags)
        raise RuntimeError("restart refused")

    monkeypatch.setattr(job, "start", fake_start)

    assert cli.main(["deliver", "poll", PHASE, "--wait", "1"]) == 2
    assert len(captured) == 1
    assert captured[0].prefer == ("claude-cli",)
    assert captured[0].exclude == ("spare",)
    assert captured[0].runner == "claude-cli"
    assert "restart refused" in capsys.readouterr().err


def test_poll_with_wait_refuses_a_crashed_run_without_its_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _world(tmp_path)
    log_dir = deliver.log_directory(repo, PHASE)
    run_dir = log_dir / "runs" / "dead-run"
    run_dir.mkdir(parents=True)
    (log_dir / "latest.json").write_text(json.dumps({"run_id": "dead-run"}), encoding="utf-8")
    monkeypatch.chdir(repo)
    started: list[str] = []

    def fake_start(*_args: object, **_kwargs: object) -> object:
        started.append("again")
        raise RuntimeError("should not restart")

    monkeypatch.setattr(job, "start", fake_start)

    assert cli.main(["deliver", "poll", PHASE, "--wait", "1"]) == 2
    assert started == []
    assert "has no request.json" in capsys.readouterr().err


def test_start_refuses_bad_flags_and_job_env_without_side_effects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _world(tmp_path)
    monkeypatch.chdir(repo)
    monkeypatch.delenv("ORCHESTRA_JOB", raising=False)
    branches_before = git(repo, "branch", "--list")

    assert cli.main(["deliver", "start", PHASE, "--runner", "missing"]) == 2
    assert "unknown runner: missing" in capsys.readouterr().err
    assert git(repo, "branch", "--list") == branches_before
    assert not (repo / ".git" / "orchestra").exists()

    monkeypatch.setenv("ORCHESTRA_JOB", "1")
    assert cli.main(["deliver", "start", PHASE]) == 2
    assert "ORCHESTRA_JOB" in capsys.readouterr().err


def test_poll_and_cancel_refuse_missing_run_and_invalid_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    repo = _world(tmp_path)
    monkeypatch.chdir(repo)

    assert cli.main(["deliver", "poll", PHASE]) == 2
    assert "no detached deliver run" in capsys.readouterr().err

    assert cli.main(["deliver", "cancel", PHASE]) == 2
    assert "no detached deliver run" in capsys.readouterr().err

    assert cli.main(["deliver", "poll", PHASE, "--wait", "-1"]) == 2
    assert "--wait" in capsys.readouterr().err
