from __future__ import annotations

import json
import sys
import time
from collections.abc import Mapping
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort
from test_impacted_task_close import EFFORT, PHASE, _task

from orchestra.canon.check_run import CHECK_RUN_TYPE, read_check_runs
from orchestra.canon.types import JsonValue
from orchestra.canon.workspace import data_dir
from orchestra.conductor.landing.land_levels import run_land_levels
from orchestra.conductor.tasks.task_checks import run_task_checks
from orchestra.conductor.verification.levels import collect as collect_module
from orchestra.conductor.verification.levels import job
from orchestra.score.planning.work_item import read_work_item
from orchestra.tools import Git
from orchestra.tuner.selection.coverage_map import MAP_FILENAME

_PYTEST = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]


def _config(*, land: bool = False, phase: bool = False) -> str:
    runner = [*_PYTEST, "{tests}", "--junitxml={report}"]
    extra = ""
    if land:
        extra += '[levels.land]\ntrigger = "land"\nbudget = 60\nchecks = ["test-impacted"]\n\n'
    if phase:
        extra += (
            '[levels.phase]\ntrigger = "phase-verify"\nbudget = 60\nchecks = ["test-impacted"]\n\n'
        )
    return (
        "[verify.unit]\n"
        f"runner = {json.dumps(runner)}\n\n"
        "[verify.test-impacted]\n"
        'base = "main"\n'
        'source_roots = ["src"]\n'
        'full_suite = ["full"]\n'
        "max_map_age_days = 14\n"
        'batches = [["tests"]]\n'
        "always = []\n\n"
        "[checks.full]\n"
        'kind = "dynamic"\n'
        'command = "true"\n\n'
        "[checks.test-impacted]\n"
        'kind = "dynamic"\n'
        'plugin = "test-impacted"\n'
        "timeout = 60\n\n"
        "[levels.task]\n"
        'trigger = "task-close"\n'
        "budget = 60\n"
        'checks = ["test-impacted"]\n\n'
        f"{extra}"
    )


def _assert_timing_fields(payload: Mapping[str, JsonValue]) -> None:
    assert payload["runner"] == "local"
    for name in ("predicted_queue_s", "predicted_run_s", "queue_s", "run_s", "duration_s"):
        assert isinstance(payload[name], (int, float)), name


def test_task_close_stores_the_runner_prediction_queue_and_run_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    project, tree, revision = _task(tmp_path, _config())

    reasons = run_task_checks(
        project,
        tree,
        phase=PHASE,
        effort=EFFORT,
        base=f"phase/{PHASE}",
        revision=revision,
        work_item=read_work_item(project.resolve("score:work-item", "a")),
    )

    assert reasons == ()
    (run,) = [run for run in read_check_runs(project.list(CHECK_RUN_TYPE)) if run.runner]
    _assert_timing_fields(run.signed_payload())


def test_phase_verification_collect_stores_the_timing_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_PINNED_CODE", raising=False)
    root = tmp_path / "repo"
    project = make_project(root)
    seed_effort(project)
    (root / "orchestra.toml").write_text(_config(phase=True), encoding="utf-8")
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_app.py").write_text(
        "def test_app():\n    assert True\n", encoding="utf-8"
    )
    git = Git(root)
    git.text("add", "-A")
    git.text("commit", "-qm", "base")
    git.text("branch", "-M", "main")
    main = git.text("rev-parse", "HEAD")
    map_path = data_dir(project) / MAP_FILENAME
    map_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "commit": main,
                "entries": {"src/app.py": ["tests/test_app.py"]},
            }
        ),
        encoding="utf-8",
    )
    git.text("switch", "-qc", "work")
    (root / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    git.text("add", "-A")
    git.text("commit", "-qm", "change")
    head = git.text("rev-parse", "HEAD")

    run_id = job.start(root, "phase-verify", head, "main", phase="p1")
    deadline = time.monotonic() + 60
    state = job.poll(root, run_id)
    while state["state"] == job.RUNNING and time.monotonic() < deadline:
        time.sleep(0.05)
        state = job.poll(root, run_id)
    assert state.get("reason") == "completed", state

    collected = collect_module.collect_run(project, root, run_id, state, phase="p1", effort="alpha")

    (run,) = read_check_runs(collected.records)
    assert run.trigger == "phase-verify"
    assert run.result == "pass"
    _assert_timing_fields(run.signed_payload())
    assert run.queue_s is not None and run.queue_s >= 0.0
    assert run.run_s is not None and run.run_s > 0.0


def test_land_stores_the_runner_prediction_queue_and_run_time(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    project = make_project(root)
    seed_effort(project)
    git = Git(root)
    (root / "src").mkdir()
    (root / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_app.py").write_text(
        "def test_app():\n    assert True\n", encoding="utf-8"
    )
    (root / "orchestra.toml").write_text(_config(land=True), encoding="utf-8")
    git.text("add", "-A")
    git.text("commit", "-qm", "base")
    git.text("branch", "-M", "main")
    main = git.text("rev-parse", "HEAD")
    map_path = data_dir(project) / MAP_FILENAME
    map_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "commit": main,
                "entries": {"src/app.py": ["tests/test_app.py"]},
            }
        ),
        encoding="utf-8",
    )
    git.text("switch", "-qc", "work")
    (root / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    git.text("add", "-A")
    git.text("commit", "-qm", "change")
    head = git.text("rev-parse", "HEAD")

    failed = run_land_levels(project, root, "p1", head, "alpha", base=main)

    assert failed == ()
    (run,) = [
        run
        for run in read_check_runs(project.list(CHECK_RUN_TYPE))
        if run.trigger == "land" and run.phase == "p1"
    ]
    _assert_timing_fields(run.signed_payload())
