"""Delivery, saved settings and queue start use resolved machine settings."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest
from deliver_run_support import PHASE_CHECKS, FakeRunner
from deliver_support import PHASE, make_world

from orchestra.canon.workspace import Workspace
from orchestra.cli import main
from orchestra.config.resolve import resolve_worktree
from orchestra.stage.deliver import job, prepare_run, queue_store
from orchestra.stage.deliver.context import Run
from orchestra.stage.deliver.saved_settings import load_saved, settings_path
from orchestra.tools import pinned_code
from orchestra.views.cli import architecture_context, render_brief

LAND_NONE = '\n[land]\nadapter = "none"\n'


@pytest.fixture
def detached(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    source = Path(__file__).resolve().parents[2]
    code = """import os
import runpy
import sys
import time
from pathlib import Path
sys.path.insert(0, sys.argv.pop(1))
from orchestra.stage.deliver import queue_run
def wait(self, root, kind, slug, may_start, gate=None, cancelled=None):
    if os.environ.get("QUEUE_TEST_CRASH"):
        with (Path(sys.argv[1]) / "test-attempts").open("a") as attempts:
            print(os.getpid(), file=attempts)
        os._exit(1)
    if cancelled is not None:
        self.sleep(60)
    while True:
        time.sleep(1)
def before_item(self):
    with (Path(sys.argv[1]) / "test-attempts").open("a") as attempts:
        print(os.getpid(), file=attempts)
    os._exit(1)
queue_run.Runner.item = wait
if os.environ.get("QUEUE_TEST_START_CRASH"):
    queue_run.Runner.checked_records = before_item
module = sys.argv.pop(1)
runpy.run_module(module, run_name="__main__")
"""
    monkeypatch.setattr(pinned_code, "export", lambda repo, destination: destination)
    monkeypatch.setattr(
        pinned_code,
        "module_argv",
        lambda path, module, args: [sys.executable, "-c", code, str(source), module, *args],
    )
    return monkeypatch


def _phase_config(extra: str = "") -> str:
    return PHASE_CHECKS + extra + LAND_NONE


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


def _global(text: str) -> Path:
    path = Path.home() / ".canon" / "config.toml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_saved_settings_pin_global_values_until_refresh(tmp_path: Path) -> None:
    path = Path.home() / ".canon" / "config.toml"
    if path.exists():
        path.unlink()
    _, repo = make_world(tmp_path, config=_phase_config())
    _global("[deliver]\njob_timeout_s = 11\n")
    _prepare(repo)
    saved = load_saved(repo, PHASE)
    assert saved is not None
    assert saved.job_timeout_s == 11
    payload = json.loads(settings_path(repo, PHASE).read_text(encoding="utf-8"))
    assert set(payload) == {
        "format",
        "save_id",
        "job_timeout_s",
        "fix_retries",
        "poll_interval_s",
        "merge_timeout_s",
        "adapter",
        "model",
        "agents",
        "origins",
    }
    assert payload["origins"]["deliver.job_timeout_s"]["layer"] == "global"
    _global("[deliver]\njob_timeout_s = 22\n")
    resumed = _prepare(repo)
    assert resumed.settings.job_timeout_s == 11
    assert resolve_worktree(repo, repo).deliver.job_timeout_s == 22
    refreshed = _prepare(repo, refresh=True)
    assert refreshed.settings.job_timeout_s == 22
    saved = load_saved(repo, PHASE)
    assert saved is not None and saved.job_timeout_s == 22


def test_queue_start_resolves_parallel(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], detached: pytest.MonkeyPatch
) -> None:
    path = Path.home() / ".canon" / "config.toml"
    if path.exists():
        path.unlink()
    _, repo = make_world(tmp_path, config=_phase_config())
    workspace = Workspace.resolve(repo)
    queue_store.add(workspace, repo, PHASE, phase=True)
    _global("[queue]\nparallel = 2\n")
    code = main(
        ["deliver", "queue", "start", "--cwd", str(repo), "--until", "2099-01-01T00:00:00+00:00"]
    )
    captured = capsys.readouterr()
    assert code == 0, captured.err
    started = json.loads(captured.out)
    assert set(started) == {"state", "run_id", "pid"}
    run_dir = job.runs_dir(queue_store.directory(repo)) / started["run_id"]
    request = json.loads((run_dir / "request.json").read_text(encoding="utf-8"))
    assert request["parallel"] == 2
    main(["deliver", "queue", "cancel", "--cwd", str(repo)])
    capsys.readouterr()
    code = main(
        [
            "deliver",
            "queue",
            "start",
            "--cwd",
            str(repo),
            "--until",
            "2099-01-01T00:00:00+00:00",
            "--parallel",
            "1",
        ]
    )
    captured = capsys.readouterr()
    assert code == 0, captured.err
    started = json.loads(captured.out)
    run_dir = job.runs_dir(queue_store.directory(repo)) / started["run_id"]
    request = json.loads((run_dir / "request.json").read_text(encoding="utf-8"))
    assert request["parallel"] == 1
    main(["deliver", "queue", "cancel", "--cwd", str(repo)])
    capsys.readouterr()
    code = main(
        [
            "deliver",
            "queue",
            "start",
            "--cwd",
            str(repo),
            "--until",
            "2099-01-01T00:00:00+00:00",
            "--parallel",
            "5",
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "--parallel" in captured.err and "1 to 4" in captured.err
