from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import REPO_ROOT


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


def test_idea_requires_kind(store, cli):
    result = _run_idea(store, "No Kind")
    assert result.returncode != 0
    assert "--kind" in result.stderr
    assert _ideas(cli) == []


def test_idea_writes_kind(store, cli):
    result = _run_idea(store, "Research It", "--kind", "evaluate")
    assert result.returncode == 0, result.stdout + result.stderr
    (idea,) = _ideas(cli)
    assert idea["payload"]["kind"] == "evaluate"
    assert "labels" not in idea["payload"]


def test_idea_capture_rejects_repair_kind_and_flake_label(store, cli):
    assert _run_idea(store, "Bug", "--kind", "repair").returncode != 0
    assert _run_idea(store, "Flaky", "--kind", "deliver", "--label", "flake").returncode != 0
    assert _ideas(cli) == []


def test_idea_writes_repeated_labels(store, cli):
    result = _run_idea(
        store, "Tune It", "--kind", "deliver", "--label", "performance", "--label", "docs"
    )
    assert result.returncode == 0, result.stdout + result.stderr
    (idea,) = _ideas(cli)
    assert idea["payload"]["labels"] == ["performance", "docs"]
    rejected = _run_idea(store, "Bad Label", "--kind", "deliver", "--label", "nonsense")
    assert rejected.returncode != 0
