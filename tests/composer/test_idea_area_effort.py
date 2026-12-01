from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from canon_support import make_project
from conftest import REPO_ROOT

from orchestra.composer.idea import IdeaError, capture


def _run_idea(store: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        dict.fromkeys([str(REPO_ROOT), *filter(None, [env.get("PYTHONPATH")])])
    )
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", "idea", *args],
        capture_output=True,
        text=True,
        cwd=str(store),
        env=env,
    )


def _ideas(cli) -> list[dict]:
    result = cli("list", "--type", "composer:idea", "--state", "active", "--full")
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)["records"]


def test_idea_refuses_area_with_effort(store, cli):
    result = _run_idea(store, "Both", "--kind", "deliver", "--area", "a", "--effort", "e")
    assert result.returncode != 0
    assert "use either --area or --effort" in result.stderr
    assert _ideas(cli) == []


def test_capture_refuses_area_with_effort(tmp_path):
    project = make_project(tmp_path / "repo")
    with pytest.raises(IdeaError, match="use either area or effort"):
        capture(project, "Both", kind="deliver", area="a", effort="e")
    assert not [r for r in project.records() if r["record_type"] == "composer:idea"]


def test_idea_accepts_area_alone_and_effort_alone(store, cli):
    for args in (("--area", "a"), ("--effort", "e")):
        result = _run_idea(store, f"Alone {args[0][2:]}", "--kind", "deliver", *args)
        assert "use either" not in result.stderr
