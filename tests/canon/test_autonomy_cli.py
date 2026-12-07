from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from canon_support import REPO, create, make_project

from orchestra.canon.project import Project


def _cli(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, PYTHONPATH=str(REPO))
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", "effort", "autonomy", *args],
        capture_output=True,
        text=True,
        cwd=repo,
        env=env,
    )


def _world(tmp_path: Path) -> Project:
    project = make_project(tmp_path)
    for effort in ("alpha", "beta", "gamma"):
        create(project, "score:effort", effort, {"goal": "g", "kind": "deliver"})
    return project


def _level(project: Project, effort: str) -> str:
    return str(project.resolve("score:effort", effort)["payload"].get("autonomy", "gated"))


def test_r05_sets_the_level_through_a_supersede(tmp_path: Path) -> None:
    project = _world(tmp_path)
    result = _cli(tmp_path, "alpha", "auto-plan", "--json")
    assert result.returncode == 0, result.stderr
    assert _level(project, "alpha") == "auto-plan"
    states = sorted(
        r["lifecycle_state"] for r in project.list("score:effort") if r["subject"] == "alpha"
    )
    assert states == ["active", "superseded"]


def test_r05_rejects_an_unknown_level_and_an_unknown_effort(tmp_path: Path) -> None:
    project = _world(tmp_path)
    assert _cli(tmp_path, "alpha", "yolo").returncode == 2
    assert _cli(tmp_path, "nope", "gated").returncode == 2
    assert _level(project, "alpha") == "gated"


def test_r07_migrate_without_constraints_prints_no_mapping(tmp_path: Path) -> None:
    project = _world(tmp_path)
    result = _cli(tmp_path, "--migrate", "--json")
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)
    assert report["mappings"] == []
    assert report["applied"] is False
    assert _level(project, "alpha") == "gated"
    assert project.list("score:constraint") == []


def test_r07_apply_without_constraints_leaves_each_effort_gated(tmp_path: Path) -> None:
    project = _world(tmp_path)
    result = _cli(tmp_path, "--migrate", "--apply", "--json")
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)["mappings"] == []
    assert _level(project, "alpha") == "gated"
    assert _level(project, "beta") == "gated"
    assert _level(project, "gamma") == "gated"
    assert project.list("score:constraint") == []


def test_r08_a_second_apply_changes_nothing(tmp_path: Path) -> None:
    project = _world(tmp_path)
    assert _cli(tmp_path, "--migrate", "--apply").returncode == 0
    before = len(project.records())
    second = _cli(tmp_path, "--migrate", "--apply", "--json")
    assert second.returncode == 0, second.stderr
    assert json.loads(second.stdout)["mappings"] == []
    assert len(project.records()) == before
