"""Task rows and task detail carry planned routing and the latest report's routing and cost."""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Iterator
from pathlib import Path

import helpers as h
import pytest
from conftest import REPO_ROOT, SCHEMA_FILES, build_store, run_cli

sys.path.insert(0, str(REPO_ROOT))
from dashboard.backend import phase as phase_mod
from orchestra.canon.project import open_store
from orchestra.views.read import task as task_mod
from orchestra.views.read.records import list_records

EFFORT = "alpha"
PHASE = "p-one"


@pytest.fixture()
def store(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    paths: list[str] = []
    for source in SCHEMA_FILES:
        target = tmp_path / source.name
        target.write_text(source.read_text())
        paths.append(str(target))
    monkeypatch.setenv("CANON_SCHEMA_PATH", ":".join(paths))
    root = build_store()
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture()
def cli(store: Path):
    def run(*args: str):
        return run_cli(*args, root=store)

    return run


@pytest.fixture()
def defs() -> dict[str, dict]:
    return h.schema_defs()


def _record(cli, defs, record_type: str, subject: str, payload: dict[str, object]) -> dict:
    h.ensure_refs(cli, defs, defs[record_type], payload)
    args = ["create", "--type", record_type, "--subject", subject, "--payload", json.dumps(payload)]
    body = h.generic_body(defs[record_type])
    if body:
        args.extend(["--body", body])
    result = cli(*args)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)["record"]


def _seed(cli, defs) -> None:
    h.create_generic_record(
        cli,
        defs,
        "score:effort",
        subject=EFFORT,
        extra_payload={"goal": "ship alpha", "kind": "deliver"},
    )
    h.create_generic_record(
        cli,
        defs,
        "score:phase",
        subject=PHASE,
        extra_payload={"effort": EFFORT, "title": PHASE, "ordinal": 1},
    )


def _task(cli, defs, subject: str, **fields: object) -> dict:
    payload: dict[str, object] = {
        "title": subject,
        "phase": PHASE,
        "kind": "deliver",
        "assignee": "",
        "effort": EFFORT,
        **fields,
    }
    return _record(cli, defs, "score:work-item", subject, payload)


def _report(cli, defs, task: dict, **fields: object) -> dict:
    payload: dict[str, object] = {
        "work_item": task["subject"],
        "result": "pass",
        "verdict": "pass",
        "revision": "abc",
        **fields,
    }
    return _record(cli, defs, "conductor:execution-report", f"{task['subject']}-report", payload)


PLAN = {
    "profile": "backend",
    "needs": ["db", "net"],
    "touches": ["orchestra/views/read/task.py"],
    "requirements": ["R3"],
}
COST = {
    "runner": "claude",
    "model": "opus",
    "tokens_total": 1200,
    "cost_usd": 0.42,
    "job_duration_s": 61.5,
    "pool": ["a", "b"],
    "policy": "cheapest",
    "dropped": ["codex"],
    "tier_moves": ["fast->deep"],
}


def _assert_cost(source: task_mod.TaskRow | task_mod.TaskDetail) -> None:
    assert (source.runner, source.model, source.tokens_total) == ("claude", "opus", 1200)
    assert (source.cost_usd, source.job_duration_s) == (0.42, 61.5)
    assert (source.pool, source.policy) == (("a", "b"), "cheapest")
    assert (source.dropped, source.tier_moves) == (("codex",), ("fast->deep",))


def _assert_plan(source: task_mod.TaskRow | task_mod.TaskDetail) -> None:
    assert source.profile == "backend"
    assert source.needs == ("db", "net")
    assert source.touches == ("orchestra/views/read/task.py",)


def test_task_rows_carry_plan_and_latest_report_fields(store, cli, defs):
    _seed(cli, defs)
    task = _task(cli, defs, "w-one", **PLAN)
    _report(cli, defs, task, **COST)
    target = open_store(store)
    rows = task_mod.task_rows(
        list_records(target, "score:work-item"),
        reports=list_records(target, "conductor:execution-report"),
    )
    row = next(r for r in rows if r.subject == "w-one")
    _assert_plan(row)
    assert row.requirements == ("R3",)
    _assert_cost(row)


def test_task_detail_carries_plan_and_latest_report_fields(store, cli, defs):
    _seed(cli, defs)
    task = _task(cli, defs, "w-one", **PLAN)
    _report(cli, defs, task, **COST)
    detail = task_mod.load_task_detail(open_store(store), task["id"])
    _assert_plan(detail)
    assert detail.requirements == ("R3",)
    _assert_cost(detail)
    assert detail.agent_work == () or all(w.report is None for w in detail.agent_work)


def test_phase_detail_tasks_include_report_fields(store, cli, defs):
    _seed(cli, defs)
    task = _task(cli, defs, "w-one", **PLAN)
    _report(cli, defs, task, **COST)
    detail = phase_mod.load_phase_detail(open_store(store), EFFORT, PHASE)
    row = next(t for t in detail.tasks if t.subject == "w-one")
    _assert_plan(row)
    _assert_cost(row)


def test_task_without_report_has_clean_defaults(store, cli, defs):
    _seed(cli, defs)
    task = _task(cli, defs, "w-bare")
    _report(cli, defs, _task(cli, defs, "w-other"), **COST)
    detail = task_mod.load_task_detail(open_store(store), task["id"])
    assert (detail.profile, detail.needs, detail.touches) == ("", (), ())
    assert (detail.runner, detail.model, detail.tokens_total, detail.cost_usd) == (
        "",
        "",
        None,
        None,
    )
    assert (detail.job_duration_s, detail.pool, detail.policy) == (None, (), "")
    assert (detail.dropped, detail.tier_moves) == ((), ())


def test_latest_report_wins(store, cli, defs):
    _seed(cli, defs)
    task = _task(cli, defs, "w-one")
    first = _report(cli, defs, task, runner="old")
    newer = _record(
        cli,
        defs,
        "conductor:execution-report",
        "w-one-report-2",
        {
            "work_item": "w-one",
            "result": "pass",
            "verdict": "pass",
            "revision": "x",
            "runner": "new",
        },
    )
    assert first["id"] != newer["id"]
    detail = task_mod.load_task_detail(open_store(store), task["id"])
    assert detail.runner == "new"
