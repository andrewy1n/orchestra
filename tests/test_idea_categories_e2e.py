from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import REPO_ROOT

_RULES_PATH = Path(__file__).parent / "composer" / "test_idea_rules.py"
_SPEC = importlib.util.spec_from_file_location("composer_idea_rules_tests", _RULES_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_RULES = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_RULES)
_create_idea = _RULES._create_idea
idea_rules_env = _RULES.idea_rules_env


def _orchestra(store: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        dict.fromkeys([str(REPO_ROOT), *filter(None, [env.get("PYTHONPATH")])])
    )
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", *args],
        capture_output=True,
        text=True,
        cwd=str(store),
        env=env,
    )


def test_idea_cannot_be_captured_without_a_kind(store, cli):
    result = _orchestra(store, "idea", "No Kind")
    assert result.returncode != 0
    listed = cli("list", "--type", "composer:idea", "--state", "active")
    assert json.loads(listed.stdout)["records"] == []


def test_captured_idea_is_listed_by_kind_in_the_roadmap(store):
    created = _orchestra(store, "idea", "Flaky Test", "--kind", "repair", "--label", "flake")
    assert created.returncode == 0, created.stdout + created.stderr
    shown = _orchestra(store, "view", "roadmap", "--kind", "repair")
    assert shown.returncode == 0, shown.stdout + shown.stderr
    assert "flaky-test" in shown.stdout
    hidden = _orchestra(store, "view", "roadmap", "--kind", "deliver")
    assert "flaky-test" not in hidden.stdout


def test_raw_create_of_an_open_idea_without_a_kind_is_rejected(store, idea_rules_env):
    result = _create_idea(store, idea_rules_env, "raw-idea", {"status": "open"})
    assert result.returncode != 0
    assert "needs a kind" in result.stdout + result.stderr
