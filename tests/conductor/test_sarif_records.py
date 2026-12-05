from __future__ import annotations

import json
import shlex
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort
from close_store_support import project_holding
from conductor_support import Cli, Phase, _packet, _review_repo_head, seed
from conftest import git
from test_close_batch_levels import PHASE as CLOSE_PHASE
from test_close_batch_levels import REQUEST, WORK_ITEM, _git_init
from test_land_levels import _check_runs
from test_land_sequence import FakeGh, land_through
from test_levels_cli import BASE, _run, _start, _wait_done, created
from test_sarif_checks import GONE, _fingerprints, _report

from orchestra.canon.project_config import load_project_config
from orchestra.conductor.tasks.close import close_batch
from orchestra.conductor.tasks.close.task_close import CloseRefused
from orchestra.conductor.verification.levels import run_trigger
from orchestra.conductor.verification.levels.records import write_check_run
from orchestra.tools import Git
from orchestra.tuner.evidence.sarif import (
    Baseline,
    baseline_of,
    baseline_path,
    parse_sarif,
    render_baseline,
)

__all__ = ["created"]

CHECK = "lint"


def _sarif_check(report: Path) -> str:
    command = f"cp {shlex.quote(str(report))} {{sarif}}"
    return f'[checks.{CHECK}]\nkind = "static"\ncommand = """{command}"""\nsarif = true\nok_exit_codes = [0, 1]\n\n'


def _level(trigger: str) -> str:
    return f'[levels.lvl]\ntrigger = "{trigger}"\nbudget = 60\nchecks = ["{CHECK}"]\n'


def _setup(
    root: Path,
    tmp_path: Path,
    trigger: str,
    *,
    held: tuple[int, ...] = (1,),
    found: tuple[int, ...] = (1, 2),
    stale: bool = True,
) -> str:
    report = tmp_path / "report.sarif"
    report.write_text(_report(*found), encoding="utf-8")
    entries = dict(baseline_of(CHECK, parse_sarif(_report(*held))).fingerprints)
    if stale:
        entries.update(GONE)
    path = baseline_path(root, CHECK)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_baseline(Baseline(CHECK, entries)), encoding="utf-8")
    config = BASE + _sarif_check(report) + _level(trigger)
    (root / "orchestra.toml").write_text(config, encoding="utf-8")
    return _fingerprints(_report(2))[0]


def _assert_findings(payload: dict, new: str) -> None:
    assert payload["new_findings"] == 1
    assert payload["new_fingerprints"] == [new]
    assert payload["stale_baseline"] == []


def test_collect_writes_one_check_run_with_the_new_findings(
    tmp_path: Path, capsys, created: list[dict]
) -> None:
    new = _setup(tmp_path, tmp_path, "phase-verify")
    Git(tmp_path).run("init", "-q")
    run_id = _start(tmp_path, capsys)
    _wait_done(tmp_path, run_id, capsys)
    argv = ["levels", "collect", "--cwd", str(tmp_path), "--run-id", run_id]
    _run([*argv, "--phase", "p1", "--effort", "e1"], capsys)
    assert len(created) == 1
    _assert_findings(created[0]["payload"], new)


def test_levels_run_reports_findings_and_warns_about_stale_entries(tmp_path: Path, capsys) -> None:
    new = _setup(tmp_path, tmp_path, "land", found=(1,))
    Git(tmp_path).run("init", "-q")
    argv = ["levels", "run", "--cwd", str(tmp_path), "--trigger", "land", "--revision", "r"]
    code, doc, err = _run(argv, capsys)
    assert code == 0, err
    (result,) = doc["results"]
    assert result["new_findings"] == 0
    assert result["new_fingerprints"] == []
    assert result["stale_baseline"] == sorted(GONE)
    for entry in GONE:
        assert any(CHECK in warning and entry in warning for warning in doc["warnings"])
        assert entry in err
    assert new not in err


def test_a_narrowed_run_lists_no_stale_entries(tmp_path: Path) -> None:
    _setup(tmp_path, tmp_path, "commit", found=(1,))
    config = (tmp_path / "orchestra.toml").read_text(encoding="utf-8")
    config = config.replace("sarif = true", 'sarif = true\nscope = ["**/*.py"]')
    config = config.replace('command = """cp', 'command = """: {files}; cp')
    (tmp_path / "orchestra.toml").write_text(config, encoding="utf-8")
    Git(tmp_path).run("init", "-q")
    run = run_trigger(tmp_path, "commit", "", base=None, changed_paths=["a.py"])
    (outcome,) = run.outcomes
    assert outcome.status == "pass"
    assert outcome.stale_baseline == ()


def test_the_store_schema_accepts_the_finding_fields(tmp_path: Path) -> None:
    project = make_project(tmp_path / "store")
    seed_effort(project)
    config = project.project_root / "orchestra.toml"
    config.write_text(BASE + _sarif_check(tmp_path / "r") + _level("land"), encoding="utf-8")
    record = write_check_run(
        project,
        phase="p1",
        effort="alpha",
        check=load_project_config(project.project_root).checks[CHECK],
        trigger="land",
        levels=("lvl",),
        revision="rev",
        result="fail",
        new_findings=1,
        new_fingerprints=("fp:1",),
        stale_baseline=("gone:1",),
    )
    assert record["payload"]["new_findings"] == 1
    assert record["payload"]["new_fingerprints"] == ["fp:1"]
    assert record["payload"]["stale_baseline"] == ["gone:1"]


def test_task_close_records_the_new_findings(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    new = _setup(root, tmp_path, "task-close")
    _git_init(root)
    with pytest.raises(CloseRefused) as refused:
        close_batch.build_batch(REQUEST, project_holding([CLOSE_PHASE, WORK_ITEM]), cwd=root)
    (op,) = [o for o in refused.value.check_run_ops if o["type"] == "tuner:check-run"]
    _assert_findings(json.loads(json.dumps(op["payload"])), new)


@pytest.fixture
def phase(store: Path, cli: Cli) -> Phase:
    return seed(store, cli)


def test_land_records_the_new_findings(phase: Phase, tmp_path: Path) -> None:
    report = tmp_path / "report.sarif"
    report.write_text(_report(2), encoding="utf-8")
    path = baseline_path(phase.repo, CHECK)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_baseline(Baseline(CHECK, dict(GONE))), encoding="utf-8")
    with (phase.repo / "orchestra.toml").open("a", encoding="utf-8") as policy:
        policy.write(
            '\n[land]\nadapter = "github-pr"\nmerge = "human"\n\n'
            + _sarif_check(report)
            + _level("land")
        )
    git(phase.repo, "add", "orchestra.toml", ".tuner")
    git(phase.repo, "commit", "-qm", "sarif level")
    _review_repo_head(phase)
    _packet(phase)
    result = land_through(phase, FakeGh())
    assert result.result == "fail"
    _assert_findings(_check_runs(phase)[CHECK]["payload"], _fingerprints(_report(2))[0])
