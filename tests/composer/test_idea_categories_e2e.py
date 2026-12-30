from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

from conftest import REPO_ROOT

_RULES_PATH = Path(__file__).with_name("test_idea_rules.py")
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


def test_idea_can_be_opened_without_a_kind(store, cli):
    result = _orchestra(store, "idea", "open", "No Kind")
    assert result.returncode == 0, result.stdout + result.stderr
    listed = cli("list", "--type", "composer:idea", "--state", "active")
    assert [r["subject"] for r in json.loads(listed.stdout)["records"]] == ["no-kind"]


def test_the_roadmap_has_no_kind_filter_and_no_kind_column(store):
    created = _orchestra(store, "idea", "open", "Research Test", "--label", "docs")
    assert created.returncode == 0, created.stdout + created.stderr
    refused = _orchestra(store, "view", "roadmap", "--kind", "evaluate")
    assert refused.returncode != 0
    assert "--kind" in refused.stderr
    shown = _orchestra(store, "view", "roadmap", "--label", "docs")
    assert shown.returncode == 0, shown.stdout + shown.stderr
    assert "research-test" in shown.stdout
    assert "kind" not in shown.stdout.lower()


def test_raw_create_of_an_open_idea_without_a_kind_is_accepted(store, idea_rules_env):
    result = _create_idea(store, idea_rules_env, "raw-idea", {"status": "open"})
    assert result.returncode == 0, result.stdout + result.stderr
