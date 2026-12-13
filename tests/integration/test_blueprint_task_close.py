from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from canon_support import create, make_project

from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.canon.types import Record
from orchestra.conductor.phases.progress.phase_progress import (
    PhaseProgress,
    open_phase_progress,
)
from orchestra.score.planning.blueprint import compute_contract_sha256
from tests.interfaces.interfaces_support import Result, invoke

PHASE = "ph"
EFFORT = "ef"
PHASE_BODY = (
    "## Problem\n\np\n\n## Approach\n\na\n\n## Exit criteria\n\ne\n\n"
    "## Landing\n\n- Repo: `{root}`\n- Worktree: `{root}/.worktrees/ph`\n"
    "- Branch: `phase/ph`\n- Base: `main`\n"
)
RUNNER = '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n\n'
CHECKS = """\
[checks.present]
kind = "static"
command = "test ! -e broken.txt"

[levels.task]
trigger = "task-close"
budget = 60
checks = ["present"]
"""


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def _item(project: Project, subject: str, depends_on: tuple[str, ...] = ()) -> None:
    project.create(
        record_type="score:work-item",
        subject=subject,
        payload={
            "title": subject,
            "assignee": "agent",
            "effort": EFFORT,
            "phase": PHASE,
            "requirements": ["R1"],
            "depends_on": list(depends_on),
        },
        body="## Description\n\nd\n",
    )


def _world(root: Path, checks: str = CHECKS) -> Project:
    project = make_project(root)
    (root / "orchestra.toml").write_text(RUNNER + checks, encoding="utf-8")
    _git(root, "add", "orchestra.toml")
    _git(root, "commit", "-qm", "base")
    _git(root, "branch", "-M", "main")
    create(project, "score:effort", EFFORT, {"goal": "g", "kind": "deliver"})
    create(
        project,
        "score:phase",
        PHASE,
        {"title": "Ph", "ordinal": 1, "effort": EFFORT},
        PHASE_BODY.format(root=root),
    )
    body = "## Contract\n\n- **R1:** It works.\n\n## Implementation Plan\n\nBuild it.\n"
    create(
        project,
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "general",
            "requirements": ["R1"],
            "protected_paths": [],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(body_sections(body)["Contract"]),
        },
        body,
    )
    _git(root, "branch", f"phase/{PHASE}", "main")
    (root / ".worktrees").mkdir()
    _git(root, "worktree", "add", "-q", str(root / ".worktrees" / PHASE), f"phase/{PHASE}")
    return project


def _run(root: Path, *args: str) -> Result:
    return invoke("orchestra", [*args, "--store", str(root)], root)


def _start(root: Path) -> dict[str, Path]:
    started = _run(root, "wave", "start", PHASE, "--json")
    assert started.code == 0, started.err + started.out
    return {task["task"]: Path(task["write_root"]) for task in json.loads(started.out)["tasks"]}


def _land(root: Path, task: str) -> Result:
    evidence = root.parent / f"{root.name}-{task}.json"
    evidence.write_text(
        json.dumps(
            {
                "subject": task,
                "kind": "deliver",
                "result": "pass",
                "verdict": "pass",
                "evidence": "built",
            }
        ),
        encoding="utf-8",
    )
    return _run(root, "task", "land", task, "--evidence", str(evidence))


def _state(project: Project, task: str) -> str:
    return project.resolve("score:work-item", task)["lifecycle_state"]


def _task_runs(project: Project) -> list[Record]:
    return [
        record
        for record in project.records()
        if record["record_type"] == "tuner:check-run"
        and record["payload"].get("trigger") == "task-close"
    ]


@pytest.fixture(autouse=True)
def _own_store(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)


def test_task_closes_and_merges_on_passing_task_checks(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    project = _world(root)
    _item(project, "a")
    tree = _start(root)["a"]
    (tree / "a.txt").write_text("a\n", encoding="utf-8")

    landed = _land(root, "a")

    assert landed.code == 0, landed.err + landed.out
    assert _state(project, "a") == "done"
    (run,) = _task_runs(project)
    assert run["payload"]["check"] == "present"
    assert run["payload"]["result"] == "pass"
    assert run["payload"]["revision"] == _git(tree, "rev-parse", "HEAD")
    ended = _run(root, "wave", "end", PHASE)
    assert ended.code == 0, ended.err + ended.out
    assert (root / ".worktrees" / PHASE / "a.txt").is_file()


def test_task_stays_open_when_a_blocking_task_check_fails(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    project = _world(root)
    _item(project, "a")
    tree = _start(root)["a"]
    (tree / "broken.txt").write_text("x\n", encoding="utf-8")

    landed = _land(root, "a")

    assert landed.code == 1, landed.err + landed.out
    assert "present" in landed.out + landed.err
    assert _state(project, "a") == "in_progress"


def test_task_closes_on_evidence_when_no_task_check_is_configured(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    project = _world(root, checks="")
    _item(project, "a")
    tree = _start(root)["a"]
    (tree / "a.txt").write_text("a\n", encoding="utf-8")

    landed = _land(root, "a")

    assert landed.code == 0, landed.err + landed.out
    assert _state(project, "a") == "done"


def test_task_that_depends_on_all_others_is_an_ordinary_task(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    project = _world(root)
    _item(project, "a")
    _item(project, "b", depends_on=("a",))
    (_start(root)["a"] / "a.txt").write_text("a\n", encoding="utf-8")
    assert _land(root, "a").code == 0
    assert _run(root, "wave", "end", PHASE).code == 0

    tree = _start(root)["b"]
    (tree / "b.txt").write_text("b\n", encoding="utf-8")
    landed = _land(root, "b")

    assert landed.code == 0, landed.err + landed.out
    assert _state(project, "b") == "done"


def test_resolving_a_merge_conflict_runs_the_task_checks(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    project = _world(root)
    _item(project, "a")
    _item(project, "b")
    trees = _start(root)
    for task, tree in trees.items():
        (tree / "shared.txt").write_text(f"{task}\n", encoding="utf-8")
        assert _land(root, task).code == 0
    assert _run(root, "wave", "end", PHASE).code == 1
    phase_tree = root / ".worktrees" / PHASE
    (phase_tree / "shared.txt").write_text("a and b\n", encoding="utf-8")
    (phase_tree / "broken.txt").write_text("x\n", encoding="utf-8")
    _git(phase_tree, "add", "shared.txt")

    refused = _run(root, "wave", "resolve", PHASE, "b")

    assert refused.code != 0
    assert "present" in refused.out + refused.err
    (phase_tree / "broken.txt").unlink()
    resolved = _run(root, "wave", "resolve", PHASE, "b")
    assert resolved.code == 0, resolved.err + resolved.out


def _progress(project: Project) -> PhaseProgress:
    return open_phase_progress(project, project.records())[PHASE]


def test_progress_of_a_blueprint_phase_asks_for_work_items_then_review(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    project = _world(root)

    assert _progress(project).current == "plan"

    _item(project, "a")
    assert _progress(project).current == "build"
    (_start(root)["a"] / "a.txt").write_text("a\n", encoding="utf-8")
    assert _land(root, "a").code == 0
    assert _run(root, "wave", "end", PHASE).code == 0

    progress = _progress(project)
    assert (progress.current, progress.reason) == ("verify", "reviewer")


BOTH_LEVELS = (
    CHECKS + '\n[levels.phase]\ntrigger = "phase-verify"\nbudget = 60\nchecks = ["present"]\n'
)


def test_a_task_close_run_does_not_satisfy_the_phase_gate(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    project = _world(root, checks=BOTH_LEVELS)
    _item(project, "a")
    (_start(root)["a"] / "a.txt").write_text("a\n", encoding="utf-8")
    assert _land(root, "a").code == 0
    assert _run(root, "wave", "end", PHASE).code == 0

    gate = _run(root, "gate", PHASE)

    assert gate.code == 1, gate.err + gate.out
    assert "check-at-head:present" in gate.out + gate.err


def test_wave_end_skips_a_task_committed_after_it_closed(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    project = _world(root)
    _item(project, "a")
    tree = _start(root)["a"]
    (tree / "a.txt").write_text("a\n", encoding="utf-8")
    assert _land(root, "a").code == 0
    (tree / "late.txt").write_text("late\n", encoding="utf-8")
    _git(tree, "add", "late.txt")
    _git(tree, "commit", "-qm", "late")

    ended = _run(root, "wave", "end", PHASE)

    assert "checks did not pass" in ended.out + ended.err
    assert not (root / ".worktrees" / PHASE / "late.txt").exists()
