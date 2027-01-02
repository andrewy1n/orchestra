from __future__ import annotations

import ast
from dataclasses import replace
from pathlib import Path
from typing import get_args

import pytest
from deliver_run_support import FakeClock
from deliver_support import PHASE, PHASE_BODY, git

from orchestra.canon.types import JsonObject
from orchestra.canon.workspace import Workspace
from orchestra.score.planning.blueprint import current_blueprint_record
from orchestra.stage import plan_write
from orchestra.stage.deliver import job, milestone, queue_report, queue_run, queue_store, sync
from tests.deliver.test_milestone_loop import (
    SLUG,
    Cut,
    MilestonePulls,
    install_evidence,
    runner,
    world,
)
from tests.deliver.test_queue_run import driver, run_directory, standalone


def test_next_actions_cover_production_stop_reasons() -> None:
    tree = ast.parse(Path(milestone.__file__).read_text())
    milestone_reasons = {
        node.args[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "Stopped"
        and node.args
        and isinstance(node.args[0], ast.Constant)
    }
    expected = {
        *milestone_reasons,
        *get_args(sync.SyncReason),
        *get_args(plan_write.StopReason),
        *(f"plan-{reason}" for reason in get_args(plan_write.StopReason)),
        "migration",
        "contract-deviation",
        "needs-human",
        "milestone-active",
        "complete",
        "cancelled",
        "environment-failure",
        "report-failed",
    }
    assert expected <= queue_report.ACTIONS.keys()
    assert queue_report.action("new-reason")


@pytest.mark.parametrize(("end", "status"), [(None, "running"), (25, "done")])
def test_report_parallel_peak(tmp_path: Path, end: int | None, status: str) -> None:
    run_dir = run_directory(tmp_path)
    entries: list[JsonObject] = [
        {
            "kind": "phase",
            "slug": "a",
            "status": "done",
            "result": {
                "started_at": 10,
                "ended_at": 20,
                "run_id": run_dir.name,
            },
        },
        {
            "kind": "phase",
            "slug": "b",
            "status": status,
            "result": {
                "started_at": 15,
                "ended_at": end,
                "run_id": run_dir.name,
            },
        },
        {
            "kind": "phase",
            "slug": "c",
            "status": "done",
            "result": {
                "started_at": 12,
                "ended_at": 30,
                "run_id": "earlier-run",
            },
        },
    ]
    queue_report.write(run_dir, entries, 100, end, "", "", parallel=2)
    report = job.read_json_object(run_dir / "report.json")
    assert report is not None and (report["parallel"], report["peak_overlap"]) == (2, 2)
    markdown = (run_dir / "report.md").read_text()
    assert "Limit on active phases: 2." in markdown and "Peak overlap: 2." in markdown


def test_report_failure_keeps_the_result(tmp_path: Path) -> None:
    run_dir = run_directory(tmp_path)
    (run_dir / "report.md").mkdir()
    response = queue_run.finalize(tmp_path, run_dir, 100, 110, "stop-time", "The stop time passed.")
    assert response["reason"] == "stop-time"
    assert response["exit_code"] == 2
    assert response["report_error"]
    assert job.read_json_object(run_dir / "result.json") == response


@pytest.mark.parametrize("cut_after", [0, 1, 2, 3])
def test_report_matches_ordered_run_after_a_worker_cut(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cut_after: int,
) -> None:
    project, repo, origin = world(tmp_path)
    standalone(project, "standalone")
    standalone(project, "broken")
    workspace = Workspace(repo)
    queue_store.add(workspace, repo, SLUG)
    queue_store.add(workspace, repo, "standalone", phase=True)
    queue_store.add(workspace, repo, "broken", phase=True)
    broken = project.resolve("score:phase", "broken")
    project.supersede(broken["id"], body=PHASE_BODY)
    root = queue_store.directory(repo)
    run_dir = run_directory(root)
    clock = FakeClock()
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    adapter = runner()
    queue = driver(repo, adapter, client, clock)
    main = git(origin, "rev-parse", "main")
    until = clock.time() + 1000

    def cut_at_checkpoint() -> float:
        report = job.read_json_object(run_dir / "report.json")
        entries = report.get("items") if report is not None else None
        if isinstance(entries, list):
            finished = sum(
                isinstance(item, dict) and item["status"] in ("done", "stopped") for item in entries
            )
            if finished == cut_after:
                raise Cut
        return clock.time()

    if cut_after:
        with pytest.raises(Cut):
            queue_run.run(root, run_dir, until, replace(queue, clock=cut_at_checkpoint))
    result = queue_run.run(root, run_dir, until, queue)
    assert result["reason"] == "complete"
    items = queue_store.items(root)
    assert [item["status"] for item in items] == ["done", "done", "stopped"]
    assert [item["crashes"] for item in items] == [0, 0, 0]
    assert adapter.roles().count("plan") == 2
    assert client.merge_bases == ["milestone/launch"]
    assert git(origin, "rev-parse", "main") == main
    assert current_blueprint_record(project.records(), PHASE) is not None
    assert current_blueprint_record(project.records(), "standalone") is not None
    report = job.read_json_object(run_dir / "report.json")
    assert report is not None and isinstance(report["items"], list)
    markdown = (run_dir / "report.md").read_text()
    for saved, item in zip(report["items"], items, strict=True):
        assert isinstance(saved, dict)
        assert {field: value for field, value in saved.items() if field != "next_action"} == item
        assert str(saved["next_action"]) in markdown
    for item, branch in zip(items[:2], ("milestone/launch", "phase/standalone"), strict=True):
        pull = client.find_pull_request(branch)
        outcome = item["result"]
        assert pull is not None and isinstance(outcome, dict)
        assert outcome["url"] == pull[1] and pull[1] in markdown
