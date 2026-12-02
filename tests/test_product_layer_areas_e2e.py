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


def _out(result: subprocess.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


def test_retiring_an_area_in_use_is_refused_and_a_retired_area_is_hidden_through_the_real_entry_points(
    store, idea_rules_env
):
    def canon(*args: str):
        return _RULES._canon(store, idea_rules_env, *args)

    for subject in ("live", "old"):
        made = canon(
            "create",
            "--type",
            "composer:area",
            "--subject",
            subject,
            "--payload",
            json.dumps({"title": subject.title()}),
            "--body",
            "## Scope\n\nTesting.",
        )
        assert made.returncode == 0, _out(made)
    effort = canon(
        "create",
        "--type",
        "score:effort",
        "--subject",
        "work",
        "--payload",
        json.dumps({"goal": "Goal", "kind": "deliver"}),
    )
    assert effort.returncode == 0, _out(effort)
    placed = _orchestra(store, "place", "work", "old")
    assert placed.returncode == 0, _out(placed)

    refused_retire = canon(
        "supersede",
        "--type",
        "composer:area",
        "--subject",
        "old",
        "--payload",
        json.dumps({"status": "retired", "replaced_by": "live"}),
    )
    assert refused_retire.returncode != 0
    assert "work" in _out(refused_retire)

    assert _orchestra(store, "place", "work", "live").returncode == 0
    retired = canon(
        "supersede",
        "--type",
        "composer:area",
        "--subject",
        "old",
        "--payload",
        json.dumps({"status": "retired", "replaced_by": "live"}),
    )
    assert retired.returncode == 0, _out(retired)
    assert canon("validate").returncode == 0

    other = canon(
        "create",
        "--type",
        "score:effort",
        "--subject",
        "other",
        "--payload",
        json.dumps({"goal": "Goal", "kind": "deliver"}),
    )
    assert other.returncode == 0, _out(other)
    refused = _orchestra(store, "place", "other", "old")
    assert refused.returncode != 0
    assert "retired" in _out(refused)

    roadmap = _orchestra(store, "view", "roadmap")
    assert roadmap.returncode == 0, _out(roadmap)
    assert "## live" in roadmap.stdout
    assert "## old" not in roadmap.stdout
