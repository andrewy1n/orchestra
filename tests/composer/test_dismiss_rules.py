from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

import pytest

from orchestra.canon.extensions import list_plugins
from orchestra.canon.types import JsonValue, Record
from orchestra.canon.validation import _rule_plugins
from orchestra.composer.idea_rules import composer_rules

REPO_ROOT = Path(__file__).resolve().parents[2]
CANON_CMD = [sys.executable, "-m", "orchestra.canon"]
PLUGIN_API = "orchestra.canon.extensions:PLUGIN_API_VERSION"
CONFIG_SHAPE = base64.urlsafe_b64encode(b'{"type":"object"}').decode().rstrip("=")


def _plugin_dist(parent: Path, dist: str, plugin_id: str, target: str) -> Path:
    info = parent / f"{dist}-0.0.0.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {dist}\nVersion: 0.0.0\n")
    (info / "entry_points.txt").write_text(
        "[orchestra.canon.rules]\n"
        f"{plugin_id} = {target}\n"
        "[orchestra.plugin_api]\n"
        f"v2 = {PLUGIN_API}\n"
        "[orchestra.plugin_config]\n"
        f"{plugin_id}__{CONFIG_SHAPE} = {target}\n"
    )
    return parent


def _env(*extra_paths: Path) -> dict[str, str]:
    env = dict(os.environ)
    paths = [str(REPO_ROOT), *map(str, extra_paths)]
    env["PYTHONPATH"] = os.pathsep.join(paths)
    return env


@pytest.fixture
def idea_rules_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    registered = any(p.plugin_id == "composer.rules" for p in list_plugins("canon.rules"))
    if registered:
        return _env()
    plugins = _plugin_dist(
        tmp_path / "idea-rules",
        "idea_rules_test",
        "composer.rules",
        "orchestra.composer.idea_rules:composer_rules",
    )
    monkeypatch.syspath_prepend(str(plugins))
    _rule_plugins.cache_clear()
    return _env(plugins)


@pytest.fixture
def store(store_template: Path, tmp_path: Path) -> Path:
    root = tmp_path / "store"
    shutil.copytree(store_template, root, symlinks=True)
    return root


def _create_idea(
    root: Path, env: dict[str, str], subject: str, payload: dict[str, object]
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            *CANON_CMD,
            "--root",
            str(root),
            "create",
            "--type",
            "composer:idea",
            "--subject",
            subject,
            "--payload",
            json.dumps(payload),
        ],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(REPO_ROOT),
    )


def _output(result: subprocess.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


def _idea(payload: Mapping[str, JsonValue], lifecycle_state: str = "active") -> Record:
    return {
        "id": "rec-idea",
        "record_type": "composer:idea",
        "subject": "idea",
        "payload": dict(payload),
        "lifecycle_state": lifecycle_state,
        "relationships": {},
        "revision": "sha256:" + "0" * 64,
        "recorded_at": "2026-01-01T00:00:00+00:00",
    }


def _errors(payload: Mapping[str, JsonValue], lifecycle_state: str = "active") -> list[str]:
    return list(
        composer_rules(
            _idea(payload, lifecycle_state),
            lambda _type, _subject: None,
            lambda _type, _field, _value: [],
        )
    )


def test_dismissed_idea_needs_reason() -> None:
    errors = _errors({"status": "dismissed"})
    assert any("dismissed_reason" in error for error in errors), errors
    blank = _errors({"status": "dismissed", "dismissed_reason": ""})
    assert any("dismissed_reason" in error for error in blank), blank
    assert _errors({"status": "dismissed", "dismissed_reason": "obsolete"}) == []
    assert _errors({"status": "open", "kind": "deliver"}) == []
    assert _errors({"status": "dismissed"}, "superseded") == []


def test_reason_needs_dismissed_status() -> None:
    for status in ("open", "promoted"):
        errors = _errors({"status": status, "kind": "deliver", "dismissed_reason": "obsolete"})
        assert any("dismissed_reason" in error for error in errors), (status, errors)
    assert _errors({"status": "promoted", "dismissed_reason": "obsolete"}, "superseded") == []
    assert _errors({"status": "dismissed", "dismissed_reason": "obsolete"}) == []


def test_duplicate_and_superseded_need_replaced_by() -> None:
    for reason in ("duplicate", "superseded"):
        missing = _errors({"status": "dismissed", "dismissed_reason": reason})
        assert any("replaced_by" in error for error in missing), (reason, missing)
        blank = _errors({"status": "dismissed", "dismissed_reason": reason, "replaced_by": ""})
        assert any("replaced_by" in error for error in blank), (reason, blank)
        replaced = _errors(
            {"status": "dismissed", "dismissed_reason": reason, "replaced_by": "other-idea"}
        )
        assert replaced == [], (reason, replaced)
    for reason in ("obsolete", "wont-do", "done-elsewhere", "unrecorded"):
        assert _errors({"status": "dismissed", "dismissed_reason": reason}) == [], reason


def test_effort_and_area_are_exclusive() -> None:
    both = _errors({"status": "open", "kind": "deliver", "effort": "composer", "area": "ideas"})
    assert any("effort" in error and "area" in error for error in both), both
    for payload in (
        {"status": "open", "kind": "deliver", "effort": "composer"},
        {"status": "open", "kind": "deliver", "area": "ideas"},
        {"status": "open", "kind": "deliver", "effort": "composer", "area": ""},
        {"status": "open", "kind": "deliver", "effort": "", "area": "ideas"},
        {"status": "open", "kind": "deliver", "effort": "  ", "area": "ideas"},
    ):
        assert _errors(payload) == [], payload
    assert _errors({"status": "open", "effort": "composer", "area": "ideas"}, "superseded") == []


def test_raw_create_runs_dismissal_rules(store: Path, idea_rules_env: dict[str, str]) -> None:
    cases: list[tuple[str, dict[str, object], str]] = [
        ("no-reason", {"status": "dismissed"}, "dismissed_reason"),
        (
            "reason-on-open",
            {"status": "open", "kind": "deliver", "dismissed_reason": "obsolete"},
            "dismissed_reason",
        ),
        (
            "dup-without-replacement",
            {"status": "dismissed", "dismissed_reason": "duplicate"},
            "replaced_by",
        ),
    ]
    for subject, payload, needle in cases:
        rejected = _create_idea(store, idea_rules_env, subject, payload)
        assert rejected.returncode != 0, (subject, _output(rejected))
        assert needle in _output(rejected), (subject, _output(rejected))
    accepted = _create_idea(
        store,
        idea_rules_env,
        "with-reason",
        {"status": "dismissed", "dismissed_reason": "obsolete"},
    )
    assert accepted.returncode == 0, _output(accepted)


def test_replaced_by_needs_a_replacement_reason() -> None:
    for payload in (
        {"status": "open", "kind": "deliver", "replaced_by": "other-idea"},
        {"status": "dismissed", "dismissed_reason": "wont-do", "replaced_by": "other-idea"},
        {"status": "dismissed", "dismissed_reason": "obsolete", "replaced_by": "other-idea"},
    ):
        errors = _errors(payload)
        assert any("replaced_by" in error for error in errors), (payload, errors)


def test_replaced_by_must_not_name_the_idea_itself() -> None:
    for reason in ("duplicate", "superseded"):
        errors = _errors({"status": "dismissed", "dismissed_reason": reason, "replaced_by": "idea"})
        assert any("itself" in error for error in errors), (reason, errors)
