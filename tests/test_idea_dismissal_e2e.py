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


def test_raw_create_of_a_dismissed_idea_without_a_reason_is_rejected(store, idea_rules_env):
    result = _create_idea(store, idea_rules_env, "gone", {"status": "dismissed"})
    assert result.returncode != 0
    assert "dismissed_reason" in result.stdout + result.stderr


def test_idea_refuses_area_together_with_effort(store, cli):
    result = _orchestra(store, "idea", "Both", "--kind", "deliver", "--area", "a", "--effort", "e")
    assert result.returncode != 0
    assert "use either --area or --effort" in result.stderr
    listed = cli("list", "--type", "composer:idea", "--state", "active")
    assert json.loads(listed.stdout)["records"] == []


def test_dismissed_idea_shows_with_its_reason_only_when_asked(store, idea_rules_env):
    created = _create_idea(
        store,
        idea_rules_env,
        "old-idea",
        {"status": "dismissed", "dismissed_reason": "wont-do"},
    )
    assert created.returncode == 0, created.stdout + created.stderr
    default = _orchestra(store, "view", "roadmap")
    assert "old-idea" not in default.stdout
    shown = _orchestra(store, "view", "roadmap", "--dismissed")
    assert shown.returncode == 0, shown.stdout + shown.stderr
    row = next(line for line in shown.stdout.splitlines() if "old-idea" in line)
    assert "wont-do" in row


def _promote(store: Path, env: dict[str, str], payload: dict[str, object]):
    return _RULES._canon(
        store,
        env,
        "supersede",
        "--type",
        "composer:idea",
        "--subject",
        "triaged",
        "--payload",
        json.dumps(payload),
    )


def test_promoting_an_idea_that_has_an_area_clears_the_area(store, cli, idea_rules_env):
    for args in (
        ("composer:area", "ideas", {"title": "Ideas"}, "## Scope\n\nTesting."),
        ("score:effort", "composer", {"goal": "Goal", "kind": "deliver"}, ""),
    ):
        kind, subject, payload, body = args
        made = cli(
            "create",
            "--type",
            kind,
            "--subject",
            subject,
            "--payload",
            json.dumps(payload),
            "--body",
            body,
        )
        assert made.returncode == 0, made.stdout + made.stderr
    created = _create_idea(
        store, idea_rules_env, "triaged", {"status": "open", "kind": "deliver", "area": "ideas"}
    )
    assert created.returncode == 0, created.stdout + created.stderr
    stale = _promote(store, idea_rules_env, {"status": "promoted", "effort": "composer"})
    assert stale.returncode != 0
    assert "not both" in stale.stdout + stale.stderr
    promoted = _promote(
        store, idea_rules_env, {"status": "promoted", "effort": "composer", "area": ""}
    )
    assert promoted.returncode == 0, promoted.stdout + promoted.stderr
