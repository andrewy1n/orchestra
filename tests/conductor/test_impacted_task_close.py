"""Task close runs impacted tests and meta checks against the task diff."""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest
from canon_support import create, make_project

from orchestra.canon.check_run import CHECK_RUN_TYPE, read_check_run
from orchestra.canon.project import Project
from orchestra.canon.project_config import is_string_mapping
from orchestra.canon.sections import body_sections
from orchestra.canon.workspace import data_dir
from orchestra.conductor.tasks import wave
from orchestra.conductor.tasks.task_checks import run_task_checks
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.score.planning.work_item import read_work_item
from orchestra.tuner.selection import impacted
from orchestra.tuner.selection.coverage_map import MAP_FILENAME
from orchestra.tuner.selection.impacted import RunResult

PHASE = "ph"
EFFORT = "ef"
PHASE_BODY = (
    "## Problem\n\np\n\n## Requirements\n\nR1: It works.\n\n## Approach\n\na\n\n"
    "## Exit criteria\n\ne\n\n"
    "## Landing\n\nbranch: phase/ph\nworktree: <repo>/.worktrees/ph\nbase: main\n"
)
_RUNNER = """\
[verify.unit]
runner = ["python", "-m", "pytest", "{tests}", "--junitxml={report}"]
"""

_CONFIG = (
    _RUNNER
    + """
[verify.test-impacted]
base = "main"
source_roots = ["src"]
full_suite = ["test-all"]
max_map_age_days = 14
batches = [["tests"]]

[checks.test-all]
kind = "dynamic"
command = "true"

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
)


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

    def fail(_root: Path, argv: Sequence[str]) -> RunResult:
        calls.append(list(argv))
        return RunResult(1, "FAILED tests/test_app.py::test_app\nassert False\n", "")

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

    assert any(reason.startswith("task check test-impacted: fail") for reason in reasons)
    assert any("FAILED tests/test_app.py::test_app" in reason for reason in reasons)
    assert any("selected: impacted tests exited 1" in reason for reason in reasons)
    assert calls and "tests/test_app.py" in calls[0]
    assert any(
        record["record_type"] == "tuner:check-run"
        and record["payload"].get("check") == "test-impacted"
        and record["payload"].get("result") == "fail"
        for record in project.records()
    )


def test_meta_checks_record_the_task_diff_and_block_unruled_suppressions(
    tmp_path: Path,
) -> None:
    config = (
        _RUNNER
        + """
[verification.trust_surface]
paths = ["app.py"]

[checks.meta-trust-surface]
kind = "static"
disposition = "block"
plugin = "meta-trust-surface"

[checks.meta-test-churn]
kind = "static"
disposition = "surface"
plugin = "meta-test-churn"

[checks.meta-diff-coverage]
kind = "dynamic"
disposition = "surface"
plugin = "meta-diff-coverage"

[verify.meta-diff-coverage]
coverage_json = "coverage.json"

[levels.task]
trigger = "task-close"
budget = 60
checks = ["meta-trust-surface", "meta-test-churn", "meta-diff-coverage"]
"""
    )
    project, tree, _ = _task(tmp_path, config)
    (tree / "app.py").write_text("x = 1  # noqa\n", encoding="utf-8")
    (tree / "coverage.json").write_text('{"files": {}}', encoding="utf-8")
    _git(tree, "add", "app.py", "coverage.json")
    _git(tree, "commit", "-qm", "add unruled suppression")
    revision = _git(tree, "rev-parse", "HEAD")

    reasons = run_task_checks(
        project,
        tree,
        phase=PHASE,
        effort=EFFORT,
        base=f"phase/{PHASE}",
        revision=revision,
        work_item=read_work_item(project.resolve("score:work-item", "a")),
    )

    assert len(reasons) == 1
    assert reasons[0].startswith("task check meta-trust-surface: fail:")
    assert "unruled suppression" in reasons[0]
    runs = [read_check_run(record) for record in project.list(CHECK_RUN_TYPE)]
    assert {run.check_name: run.result for run in runs} == {
        "meta-trust-surface": "fail",
        "meta-test-churn": "pass",
        "meta-diff-coverage": "fail",
    }
    assert all(run.trigger == "task-close" and run.revision == revision for run in runs)
    for run in runs:
        output = run.record.get("body")
        assert output is not None
        body: object = json.loads(output)
        assert is_string_mapping(body)
        assert body["base"] == f"phase/{PHASE}"
        assert body["head"] == revision
        if run.check_name == "meta-trust-surface":
            assert body["trust_surface_hits"] == ["app.py"]
            assert body["unruled_suppressions"] == ["app.py:1"]


def _task(tmp_path: Path, config: str = _CONFIG) -> tuple[Project, Path, str]:
    project = make_project(tmp_path)
    (tmp_path / "orchestra.toml").write_text(config, encoding="utf-8")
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
            "template_version": 1,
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


def test_selection_reads_the_map_where_fetch_stores_it(tmp_path: Path) -> None:
    project, tree, _ = _task(tmp_path)
    assert impacted.coverage_map_path(tree) == data_dir(project) / MAP_FILENAME


def _write_map(tree: Path) -> None:
    path = impacted.coverage_map_path(tree)
    assert path.name == MAP_FILENAME
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "commit": _git(tree, "rev-parse", "main"),
                "entries": {"app.py": ["tests/test_app.py"]},
            }
        ),
        encoding="utf-8",
    )
