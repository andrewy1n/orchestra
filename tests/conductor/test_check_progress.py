"""Live check progress: states, output files, and runs that lost their process."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from orchestra.conductor.agents.telemetry import (
    TelemetryError,
    TelemetryInputError,
    phase_deliver_dir,
)
from orchestra.conductor.verification.levels import run_trigger
from orchestra.conductor.verification.levels.progress import (
    CheckWatch,
    check_output_path,
    read_check_runs_progress,
    watch_checks,
)

PHASE = "p1"
CONFIG = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

[checks.good]
kind = "static"
command = "echo all good"

[checks.bad]
kind = "static"
command = "echo it broke; exit 3"

[levels.phase]
trigger = "phase-verify"
budget = 60
checks = ["good", "bad"]
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "orchestra.toml").write_text(CONFIG, encoding="utf-8")
    return tmp_path


def _watch(repo: Path) -> CheckWatch:
    phase_deliver_dir(repo, PHASE).mkdir(parents=True, exist_ok=True)
    watch = watch_checks(repo, PHASE, trigger="phase-verify", scope=PHASE, revision="rev1")
    assert watch is not None
    return watch


def test_a_phase_without_a_delivery_leaves_no_files(repo: Path) -> None:
    assert watch_checks(repo, PHASE, trigger="phase-verify", scope=PHASE, revision="rev1") is None
    assert read_check_runs_progress(repo, PHASE) == ()


def test_a_watched_trigger_records_each_check_and_its_output(repo: Path) -> None:
    run_trigger(repo, "phase-verify", "rev1", base="main", watch=_watch(repo))

    (run,) = read_check_runs_progress(repo, PHASE)
    assert (run.trigger, run.scope, run.revision, run.state) == (
        "phase-verify",
        PHASE,
        "rev1",
        "finished",
    )
    assert {check.name: check.status for check in run.checks} == {"good": "pass", "bad": "fail"}
    assert all(check.seconds is not None and check.started_at for check in run.checks)
    output = check_output_path(repo, PHASE, run.run_id, "bad")
    assert output.read_text(encoding="utf-8") == "it broke\n"


def test_a_run_shows_its_place_while_it_is_active(repo: Path) -> None:
    watch = _watch(repo)
    watch.planned(("lint", "unit", "docs"))
    watch.finished(
        "lint", "pass", seconds=2.0, queued_s=0.0, reason="", reused=False, output="clean\n"
    )
    watch.started("unit")
    watch.queued("unit")

    (queued,) = read_check_runs_progress(repo, PHASE)
    assert queued.state == "running"
    assert [check.status for check in queued.checks] == ["pass", "queued", "waiting"]

    watch.queued(None)

    (running,) = read_check_runs_progress(repo, PHASE)
    assert [check.status for check in running.checks] == ["pass", "running", "waiting"]
    assert check_output_path(repo, PHASE, running.run_id, "lint").read_text() == "clean\n"


def test_a_run_whose_process_ended_is_interrupted(repo: Path) -> None:
    _watch(repo).planned(("unit",))
    (path,) = (phase_deliver_dir(repo, PHASE) / "checks").glob("*/progress.json")
    value = json.loads(path.read_text(encoding="utf-8"))
    path.write_text(json.dumps({**value, "pid": 2**22 + 1}), encoding="utf-8")

    (run,) = read_check_runs_progress(repo, PHASE)
    assert run.state == "interrupted"


def test_a_damaged_progress_file_is_reported_with_its_path(repo: Path) -> None:
    _watch(repo).planned(("unit",))
    (path,) = (phase_deliver_dir(repo, PHASE) / "checks").glob("*/progress.json")
    path.write_text('{"state": "running"}', encoding="utf-8")

    with pytest.raises(TelemetryError, match=r"progress\.json"):
        read_check_runs_progress(repo, PHASE)


@pytest.mark.parametrize(("run", "name"), [("../x", "unit"), ("run", "../unit"), ("", "unit")])
def test_an_output_name_cannot_leave_the_run_directory(repo: Path, run: str, name: str) -> None:
    with pytest.raises(TelemetryInputError):
        check_output_path(repo, PHASE, run, name)
