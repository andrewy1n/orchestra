"""Task close runs test-impacted, and a failing selected test blocks the task."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest
from canon_support import create, make_project

from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.conductor.tasks import wave
from orchestra.conductor.tasks.task_checks import run_task_checks
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.score.planning.work_item import read_work_item
from orchestra.tuner.selection import impacted
from orchestra.tuner.selection.coverage_map import MAP_FILENAME

PHASE = "ph"
EFFORT = "ef"
PHASE_BODY = (
    "## Problem\n\np\n\n## Requirements\n\nR1: It works.\n\n## Approach\n\na\n\n"
    "## Exit criteria\n\ne\n\n"
    "## Landing\n\nbranch: phase/ph\nworktree: <repo>/.worktrees/ph\nbase: main\n"
)
_CONFIG = """\
[verify.unit]
runner = ["python", "-m", "pytest", "{tests}", "--junitxml={report}"]

[checks.test-impacted]
kind = "dynamic"
disposition = "block"
plugin = "test-impacted"
timeout = 60

[levels.task]
trigger = "task-close"
budget = 60
checks = ["test-impacted"]
"""


def _git(root: Path, *args: str) -> str:
    from orchestra.tools import Git

    return Git(root).text(*args)


def test_a_failing_selected_test_blocks_task_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    project, tree, revision = _task(tmp_path)
    calls: list[list[str]] = []

    def fail(_root: Path, argv: Sequence[str]) -> int:
        calls.append(list(argv))
        return 1

    monkeypatch.setattr(impacted, "run_argv", fail)

    reasons = run_task_checks(
        project,
        tree,
        phase=PHASE,
        effort=EFFORT,
        base=f"phase/{PHASE}",
        revision=revision,
        work_item=read_work_item(project.resolve("score:work-item", "a")),
    )

    assert "task check test-impacted: fail" in reasons
    assert calls and "tests/test_app.py" in calls[0]
    assert any(
        record["record_type"] == "tuner:check-run"
        and record["payload"].get("check") == "test-impacted"
        and record["payload"].get("result") == "fail"
        for record in project.records()
    )


def _task(tmp_path: Path) -> tuple[Project, Path, str]:
    project = make_project(tmp_path)
    (tmp_path / "orchestra.toml").write_text(_CONFIG, encoding="utf-8")
    _git(tmp_path, "add", "orchestra.toml")
    _git(tmp_path, "commit", "-qm", "checks")
    _git(tmp_path, "branch", "-M", "main")
    create(project, "score:effort", EFFORT, {"goal": "g", "kind": "deliver"})
    create(
        project,
        "score:phase",
        PHASE,
        {"title": "Ph", "ordinal": 1, "effort": EFFORT},
        PHASE_BODY,
    )
    body = "## Contract\n\n- **R1:** It works.\n\n## Implementation Plan\n\nBuild.\n"
    create(
        project,
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "general",
            "requirements": ["R1"],
            "contract_sha256": compute_contract_sha256(body_sections(body)["Contract"]),
        },
        body,
    )
    _git(tmp_path, "branch", f"phase/{PHASE}", "main")
    (tmp_path / ".worktrees").mkdir()
    _git(tmp_path, "worktree", "add", "-q", str(tmp_path / ".worktrees" / PHASE), f"phase/{PHASE}")
    create(
        project,
        "score:work-item",
        "a",
        {
            "title": "a",
            "phase": PHASE,
            "kind": "deliver",
            "assignee": "agent",
            "effort": EFFORT,
            "requirements": ["R1"],
            "depends_on": [],
        },
        "## Description\n\nd\n\n## Approach\n\na\n",
    )
    wave.start(project, tmp_path, PHASE)
    tree = tmp_path / ".worktrees" / "ph--a"
    (tree / "app.py").write_text("x = 1\n", encoding="utf-8")
    (tree / "tests").mkdir()
    (tree / "tests" / "test_app.py").write_text(
        "def test_app():\n    assert True\n", encoding="utf-8"
    )
    _git(tree, "add", "app.py", "tests/test_app.py")
    _git(tree, "commit", "-qm", "cover app")
    _write_map(tree)
    return project, tree, _git(tree, "rev-parse", "HEAD")


def _write_map(tree: Path) -> None:
    path = impacted.coverage_map_path(tree)
    assert path.name == MAP_FILENAME
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "commit": "a" * 40,
                "entries": {"app.py": ["tests/test_app.py"]},
            }
        ),
        encoding="utf-8",
    )
