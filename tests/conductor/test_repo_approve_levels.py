from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from conductor.test_approve_gate import PHASE, STAGES, Stage, _seed

from orchestra.canon.project_config import load_project_config
from orchestra.conductor.verification.levels.approve_gate import run_approve_gate
from orchestra.tools import Git
from orchestra.tuner.catalog import select_checks

REPO = Path(__file__).resolve().parents[2]
every_stage = pytest.mark.parametrize("stage", STAGES, ids=("spec", "design", "plan"))


@every_stage
def test_repo_catalog_blocks_on_analyze_at_each_approve_trigger(stage: Stage) -> None:
    selected = select_checks(load_project_config(REPO), stage.trigger)

    assert [(s.check.id, s.check.plugin, s.gate) for s in selected] == [
        ("analyze", "analyze", "block")
    ]


def test_repo_catalog_fails_a_task_plan_without_acceptances(tmp_path: Path) -> None:
    project = _seed(tmp_path, with_acceptance=False)
    shutil.copy(REPO / "orchestra.toml", tmp_path / "orchestra.toml")
    git = Git(tmp_path)
    git.text("add", "orchestra.toml")
    git.text("commit", "-qm", "Adopt the repo catalog")

    gate = run_approve_gate(project, project.records(), phase=PHASE, effort="alpha", step="tasks")

    assert [name.split()[0] for name in gate.blocking] == ["analyze"]
    [run] = gate.check_runs
    payload = run["payload"]
    assert isinstance(payload, dict)
    assert payload["result"] == "fail"
