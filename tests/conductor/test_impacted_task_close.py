"""Task close runs impacted tests and meta checks against the task diff."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from canon_support import create, make_project

from orchestra.canon.check_run import CHECK_RUN_TYPE, read_check_run, read_check_runs
from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.canon.workspace import data_dir
from orchestra.conductor.agents.telemetry import phase_deliver_dir
from orchestra.conductor.tasks import land_task, wave
from orchestra.conductor.tasks.close import task_close
from orchestra.conductor.tasks.task_checks import run_task_checks
from orchestra.conductor.verification.levels import run_trigger
from orchestra.conductor.verification.levels.cache_lookup import phase_cache_lookup
from orchestra.conductor.verification.levels.progress import (
    check_output_path,
    read_check_runs_progress,
)
from orchestra.conductor.verification.levels.records import (
    RESULT_BY_STATUS,
    new_check_run,
    write_check_runs,
)
from orchestra.conductor.verification.levels.runner import CheckOutcome
from orchestra.config.project_config import is_string_mapping, load_project_config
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


_LOG_ARGS = "import json,sys; open('runner-calls.jsonl','a').write(json.dumps(sys.argv[1:])+'\\n')"


def _meta_runner(fail: bool) -> str:
    body = _LOG_ARGS
    if fail:
        body += "; print('FAILED tests/test_app.py::test_app'); print('assert False'); sys.exit(1)"
    runner = ["python", "-c", body, "{tests}", "--junitxml={report}"]
    return "\n[verify.meta]\nrunner = " + json.dumps(runner) + "\n"


def _runner_calls(tree: Path) -> list[list[str]]:
    path = tree / "runner-calls.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def test_a_failing_selected_test_blocks_task_close(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    project, tree, revision = _task(tmp_path, _CONFIG + _meta_runner(fail=True))

    reasons = run_task_checks(
        project,
        tree,
        phase=PHASE,
        effort=EFFORT,
        base=f"phase/{PHASE}",
        revision=revision,
        work_item=read_work_item(project.resolve("score:work-item", "a")),
    )

    calls = _runner_calls(tree)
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


def test_the_impacted_tests_write_their_output_beside_the_delivery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    project, tree, revision = _task(tmp_path)
    phase_deliver_dir(tree, PHASE).mkdir(parents=True)

    run_task_checks(
        project,
        tree,
        phase=PHASE,
        effort=EFFORT,
        base=f"phase/{PHASE}",
        revision=revision,
        work_item=read_work_item(project.resolve("score:work-item", "a")),
    )

    (run,) = read_check_runs_progress(tree, PHASE)
    assert [check.name for check in run.checks] == ["test-impacted"]
    output = check_output_path(tree, PHASE, run.run_id, "test-impacted").read_text()
    assert "test session starts" in output
    assert "1 passed" in output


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
disposition = "advise"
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


_REUSE_CONFIG = (
    _CONFIG.replace("timeout = 60", "timeout = 60\ncache = true")
    + """
[levels.phase]
trigger = "phase-verify"
budget = 60
checks = ["test-impacted"]
"""
    + _meta_runner(fail=False)
)


def _verify_phase(project: Project, tree: Path) -> CheckOutcome:
    revision = _git(tree, "rev-parse", "HEAD")
    run = run_trigger(
        tree,
        "phase-verify",
        revision,
        base="main",
        phase=PHASE,
        cache_lookup=phase_cache_lookup(
            lambda: project.list(CHECK_RUN_TYPE), PHASE, "phase-verify"
        ),
    )
    (outcome,) = run.outcomes
    write_check_runs(
        project,
        [
            new_check_run(
                phase=PHASE,
                effort=EFFORT,
                check=load_project_config(tree).checks[outcome.check_id],
                trigger="phase-verify",
                levels=outcome.levels,
                revision=revision,
                result=RESULT_BY_STATUS[outcome.status],
                body=outcome.output_tail,
                execution_digest=outcome.execution_digest,
                scope_digest=outcome.scope_digest,
                reused_from=outcome.reused_from,
            )
        ],
    )
    return outcome


def _output(outcome: CheckOutcome) -> dict[str, object]:
    body: object = json.loads(outcome.output_tail)
    assert is_string_mapping(body)
    return dict(body)


def test_phase_verification_reuses_the_task_close_result_for_the_same_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    project, task_tree, _ = _task(tmp_path, _REUSE_CONFIG)
    evidence = tmp_path.parent / f"{tmp_path.name}-evidence.json"
    evidence.write_text(
        json.dumps(
            {
                "subject": "a",
                "kind": "deliver",
                "result": "pass",
                "verdict": "pass",
                "evidence": "ran",
            }
        ),
        encoding="utf-8",
    )
    landed = land_task.land(project, tmp_path, "a", evidence)
    closure = task_close.close(project, landed, frozenset({"R1"}))
    assert closure.state == "done", closure.reasons
    calls = _runner_calls(task_tree)
    assert len(calls) == 1
    (closed,) = read_check_runs(project.list(CHECK_RUN_TYPE))
    phase_tree = tmp_path / ".worktrees" / PHASE
    _git(phase_tree, "merge", "-q", "--ff-only", _git(task_tree, "rev-parse", "HEAD"))
    (tmp_path / "other.txt").write_text("main moved\n", encoding="utf-8")
    _git(tmp_path, "add", "other.txt")
    _git(tmp_path, "commit", "-qm", "move main")

    same = _verify_phase(project, phase_tree)

    assert same.status == "pass"
    assert same.reused_from == closed.id
    assert same.output_tail == closed.record.get("body")
    assert len(_runner_calls(task_tree) + _runner_calls(phase_tree)) == 1

    (phase_tree / "tests" / "test_later.py").write_text("def test_later():\n    pass\n")
    _git(phase_tree, "add", "tests/test_later.py")
    _git(phase_tree, "commit", "-qm", "repair")

    repaired = _verify_phase(project, phase_tree)

    calls = _runner_calls(task_tree) + _runner_calls(phase_tree)
    assert repaired.reused_from is None
    assert len(calls) == 2
    assert [arg for arg in calls[1] if arg.endswith(".py")] == ["tests/test_later.py"]
    earlier = _output(repaired)["earlier"]
    assert is_string_mapping(earlier)
    assert earlier["revision"] == closed.revision

    _git(phase_tree, "merge", "-q", "--no-edit", "main")

    merged = _verify_phase(project, phase_tree)

    calls = _runner_calls(task_tree) + _runner_calls(phase_tree)
    assert merged.reused_from is None
    assert len(calls) == 3
    assert "earlier" not in _output(merged)
    assert {"tests/test_app.py", "tests/test_later.py"} <= set(calls[2])
