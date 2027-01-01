from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort
from test_impacted_task_close import EFFORT, PHASE, _task

from orchestra.canon.check_run import CHECK_RUN_TYPE, read_check_runs
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.workspace import data_dir
from orchestra.conductor.landing.land_levels import run_land_levels
from orchestra.conductor.tasks.task_checks import run_task_checks
from orchestra.conductor.verification.levels import collect as collect_module
from orchestra.conductor.verification.levels import job
from orchestra.score.planning.work_item import read_work_item
from orchestra.tools import Git
from orchestra.tuner.selection.coverage_map import MAP_FILENAME

_PYTEST = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]


def _config(*, land: bool = False) -> str:
    runner = [*_PYTEST, "{tests}", "--junitxml={report}"]
    extra = (
        '[levels.land]\ntrigger = "land"\nbudget = 60\nchecks = ["test-impacted"]\n' if land else ""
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


def test_phase_verification_collect_stores_the_timing_fields(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    seed_effort(project)
    root = tmp_path
    runner = [*_PYTEST, "{tests}", "--junitxml={report}"]
    (root / "orchestra.toml").write_text(
        "[verify.unit]\n"
        f"runner = {json.dumps(runner)}\n\n"
        '[checks.tests]\nkind = "dynamic"\ncommand = "true"\n\n'
        '[levels.phase]\ntrigger = "phase-verify"\nbudget = 60\nchecks = ["tests"]\n',
        encoding="utf-8",
    )
    run_id = "a" * 32
    directory = root / ".suite" / "levels" / run_id
    directory.mkdir(parents=True)
    job.write_json(
        directory / "request.json",
        {
            "run_id": run_id,
            "root": str(root),
            "trigger": "phase-verify",
            "revision": "rev1",
            "base": "main",
            "store": None,
            "kind": None,
            "domain": None,
            "phase": "p1",
            "only_checks": None,
        },
    )
    state: JsonObject = {
        "run_id": run_id,
        "state": "done",
        "reason": "completed",
        "duration_s": 3.0,
        "results": [
            {
                "check_id": "tests",
                "status": "pass",
                "gate": "block",
                "levels": ["phase"],
                "exit_code": 0,
                "duration_s": 2.5,
                "timed_out": False,
                "reason": "ok",
                "runner": "local",
                "predicted_queue_s": 1.25,
                "predicted_run_s": 2.0,
                "queue_s": 0.5,
                "run_s": 1.75,
            }
        ],
        "levels": [],
    }

    collected = collect_module.collect_run(project, root, run_id, state, phase="p1", effort="alpha")

    (run,) = read_check_runs(collected.records)
    _assert_timing_fields(run.signed_payload())
    assert run.queue_s == pytest.approx(0.5)
    assert run.run_s == pytest.approx(1.75)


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
