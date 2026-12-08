from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from canon_support import create, make_project

from orchestra.canon.project import Project
from orchestra.cli import main as cli_main
from orchestra.conductor.tasks import execution_cost, land_task

PHASE = "cost-phase"
EFFORT = "cost-effort"
START = datetime(2026, 1, 1, tzinfo=timezone.utc)
EVIDENCE = {
    "subject": "cost-task",
    "kind": "deliver",
    "result": "pass",
    "verdict": "pass",
    "evidence": "Acceptance passed.",
}


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return result.stdout.strip()


def _world(root: Path) -> tuple[Project, Path, Path]:
    project = make_project(root)
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    (root / "base.txt").write_text("base\n")
    _git(root, "add", "base.txt")
    _git(root, "commit", "-qm", "base")
    _git(root, "branch", "-M", "main")
    create(project, "score:effort", EFFORT, {"goal": "Cost", "kind": "deliver"})
    create(
        project,
        "score:phase",
        PHASE,
        {"title": "Execution cost", "ordinal": 1, "effort": EFFORT, "weight": "light"},
        "## Problem\n\nProblem.\n\n## Requirements\n\nR1: Measure the dispatch.\n\n"
        "## Approach\n\nApproach.\n\n## Exit criteria\n\nCriteria.\n\n## Landing\n\n"
        "branch: phase/cost-phase\nbase: main\n",
    )
    _git(root, "branch", f"phase/{PHASE}", "main")
    worktrees = root / ".worktrees"
    worktrees.mkdir()
    phase_tree = worktrees / PHASE
    _git(root, "worktree", "add", "-q", str(phase_tree), f"phase/{PHASE}")
    create(
        project,
        "score:work-item",
        "cost-task",
        {
            "title": "Measure dispatch cost",
            "phase": PHASE,
            "kind": "deliver",
            "assignee": "",
            "effort": EFFORT,
            "executor": "inline",
            "requirements": ["R1"],
        },
        "## Description\n\nMeasure dispatch cost.\n\n## Approach\n\nDo it.",
    )
    evidence_path = root / "evidence.json"
    return project, root, evidence_path


def _invoke(
    root: Path, args: list[str], capsys: pytest.CaptureFixture[str]
) -> tuple[int, str, str]:
    argv = [*args, "--cwd", str(root), "--store", str(root), "--json"]
    try:
        code = cli_main(argv)
    except SystemExit as exc:
        code = int(exc.code) if isinstance(exc.code, int) else 1
    output = capsys.readouterr()
    return code, output.out, output.err


def _evidence(path: Path, *, result: str, verdict: str) -> None:
    path.write_text(json.dumps({**EVIDENCE, "result": result, "verdict": verdict}))


def test_cli_start_and_two_landings_measure_the_same_dispatch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    project, repo, evidence_path = _world(tmp_path)
    clock = [START]
    monkeypatch.setattr(execution_cost, "utc_now", lambda: clock[0])
    monkeypatch.setattr(land_task, "utc_now", lambda: clock[0])

    code, output, error = _invoke(repo, ["wave", "start", PHASE], capsys)

    assert code == 0, error
    task = project.resolve("score:work-item", "cost-task")
    first_dispatch = task["payload"]["dispatch_id"]
    assert task["lifecycle_state"] == "in_progress"
    assert task["payload"]["dispatch_started_at"] == START.isoformat(timespec="microseconds")
    assert json.loads(output)["tasks"][0]["task"] == "cost-task"

    clock[0] += timedelta(seconds=12)
    _evidence(evidence_path, result="fail", verdict="fail")
    code, _, error = _invoke(
        repo,
        ["task", "land", "cost-task", "--evidence", str(evidence_path)],
        capsys,
    )
    assert code == 1, error
    first_report = project.list("conductor:execution-report")[-1]
    assert first_report["payload"]["dispatch_id"] == first_dispatch
    assert first_report["payload"]["duration_s"] == 12
    task = project.resolve("score:work-item", "cost-task")
    assert task["lifecycle_state"] == "in_progress"
    write_root = Path(str(task["payload"]["write_root"]))
    create(
        project,
        "tuner:check-run",
        "cost-task",
        {
            "criterion_id": "R1",
            "revision": _git(write_root, "rev-parse", "HEAD"),
            "result": "pass",
            "effort": EFFORT,
            "phase": PHASE,
            "method": "check",
            "signed_by": "",
        },
    )

    clock[0] += timedelta(seconds=20)
    _evidence(evidence_path, result="pass", verdict="pass")
    code, _, error = _invoke(
        repo,
        ["task", "land", "cost-task", "--evidence", str(evidence_path)],
        capsys,
    )
    assert code == 0, error
    reports = project.list("conductor:execution-report")
    assert len(reports) == 2
    measured = [
        (report["payload"]["dispatch_id"], report["payload"]["duration_s"]) for report in reports
    ]
    assert (first_dispatch, 12) in measured
    assert (first_dispatch, 32) in measured
