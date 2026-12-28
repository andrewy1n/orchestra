from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from orchestra.canon.extensions import list_plugins
from orchestra.canon.project import open_store
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.validation import _rule_plugins, validate_store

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


def _canon(root: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [*CANON_CMD, "--root", str(root), *args],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(REPO_ROOT),
    )


def _create_idea(
    root: Path, env: dict[str, str], subject: str, payload: dict[str, object]
) -> subprocess.CompletedProcess[str]:
    return _canon(
        root,
        env,
        "create",
        "--type",
        "composer:idea",
        "--subject",
        subject,
        "--payload",
        json.dumps(payload),
    )


def _output(result: subprocess.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


def _stored_idea(subject: str, payload: JsonObject, status_state: str = "active") -> Record:
    return {
        "id": f"rec-{subject}",
        "record_type": "composer:idea",
        "subject": subject,
        "payload": payload,
        "lifecycle_state": status_state,
        "relationships": {},
        "revision": "sha256:" + "0" * 64,
        "recorded_at": "2026-01-01T00:00:00+00:00",
    }


def test_open_idea_without_kind_fails(store: Path, idea_rules_env: dict[str, str]) -> None:
    schemas = open_store(store).schemas()
    errors = validate_store(schemas, [_stored_idea("needs-kind", {"status": "open"})])
    assert any("needs a kind" in error for error in errors), errors
    kinded = validate_store(
        schemas, [_stored_idea("has-kind", {"status": "open", "kind": "deliver"})]
    )
    assert kinded == []


def test_promoted_and_dismissed_idea_without_kind_pass(
    store: Path, idea_rules_env: dict[str, str]
) -> None:
    for subject, status in (("was-promoted", "promoted"), ("was-dismissed", "dismissed")):
        created = _create_idea(
            store,
            idea_rules_env,
            subject,
            {
                "status": status,
                **({"dismissed_reason": "unrecorded"} if status == "dismissed" else {}),
            },
        )
        assert created.returncode == 0, _output(created)
    validated = _canon(store, idea_rules_env, "validate")
    assert validated.returncode == 0, _output(validated)
    rejected = _create_idea(store, idea_rules_env, "still-open", {"status": "open"})
    assert rejected.returncode != 0, _output(rejected)


def test_raw_create_open_idea_without_kind_fails(
    store: Path, idea_rules_env: dict[str, str]
) -> None:
    rejected = _create_idea(store, idea_rules_env, "raw-open", {"status": "open"})
    assert rejected.returncode != 0, _output(rejected)
    assert "kind" in _output(rejected)
    accepted = _create_idea(
        store, idea_rules_env, "raw-kinded", {"status": "open", "kind": "deliver"}
    )
    assert accepted.returncode == 0, _output(accepted)


def test_open_ideas_refuse_flake_and_repair(store: Path, idea_rules_env: dict[str, str]) -> None:
    wrong = _create_idea(
        store,
        idea_rules_env,
        "flaky-deliver",
        {"status": "open", "kind": "deliver", "labels": ["flake"]},
    )
    assert wrong.returncode != 0, _output(wrong)
    assert "flake" in _output(wrong)
    assert "orchestra repair open" in _output(wrong)
    right = _create_idea(
        store,
        idea_rules_env,
        "flaky-repair",
        {"status": "open", "kind": "repair", "labels": ["flake"]},
    )
    assert right.returncode != 0, _output(right)
    assert "kind repair" in _output(right)
    assert "orchestra repair open" in _output(right)
    other = _create_idea(
        store,
        idea_rules_env,
        "slow-deliver",
        {"status": "open", "kind": "deliver", "labels": ["performance"]},
    )
    assert other.returncode == 0, _output(other)


@pytest.mark.parametrize("status", ["promoted", "dismissed"])
def test_legacy_repair_ideas_keep_kind_and_labels(
    store: Path, idea_rules_env: dict[str, str], status: str
) -> None:
    payload = {"status": status, "kind": "repair", "labels": ["flake"]}
    if status == "dismissed":
        payload["dismissed_reason"] = "wont-do"
    result = _create_idea(store, idea_rules_env, "historical", payload)
    assert result.returncode == 0, _output(result)


def test_raising_rule_plugin_is_a_validation_error(store: Path, tmp_path: Path) -> None:
    module_dir = tmp_path / "boom-module"
    module_dir.mkdir()
    (module_dir / "boom_rule.py").write_text(
        "def rule(record, resolve_subject):\n    raise RuntimeError('boom')\n"
    )
    plugins = _plugin_dist(tmp_path / "boom-dist", "boom_rule_test", "test.boom", "boom_rule:rule")
    env = _env(plugins, module_dir)
    created = _create_idea(
        store, _env(), "any-idea", {"status": "dismissed", "dismissed_reason": "unrecorded"}
    )
    assert created.returncode == 0, _output(created)
    validated = _canon(store, env, "validate")
    assert validated.returncode != 0, _output(validated)
    assert "test.boom" in _output(validated)
    assert "Traceback" not in _output(validated)


def test_superseded_open_idea_without_kind_passes(
    store: Path, idea_rules_env: dict[str, str]
) -> None:
    schemas = open_store(store).schemas()
    history = _stored_idea("old-version", {"status": "open"}, "superseded")
    assert not any("needs a kind" in error for error in validate_store(schemas, [history]))
    current = _stored_idea("current-version", {"status": "open"})
    assert any("needs a kind" in error for error in validate_store(schemas, [current]))
