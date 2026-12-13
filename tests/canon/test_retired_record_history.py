"""One historical retired record stays readable and cannot be written again."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from orchestra.canon.project import open_store
from orchestra.canon.validation import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[2]
SCORE_MODULE = REPO_ROOT / "orchestra" / "score" / "schemas" / "score.json"
CANON_CMD = [sys.executable, "-m", "orchestra.canon"]


def _git(root: Path, *args: str) -> None:
    done = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    if done.returncode != 0:
        raise AssertionError(done.stdout + done.stderr)


def _repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q")
    _git(path, "config", "user.email", "t@test")
    _git(path, "config", "user.name", "test")
    _git(path, "commit", "--allow-empty", "-qm", "init")
    return path


def _canon(root: Path, schema_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "CANON_SCHEMA_PATH": str(schema_path)}
    return subprocess.run(
        [*CANON_CMD, "--root", str(root), *args],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
        env=env,
    )


def _output(result: subprocess.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


def test_historical_position_remains_valid_after_retirement(tmp_path: Path) -> None:
    module = json.loads(SCORE_MODULE.read_text())
    module["version"] = "2.7.0"
    retired = module["retired_types"]
    assert isinstance(retired, list)
    module["retired_types"] = [name for name in retired if name != "position"]
    schema = tmp_path / "score.json"
    schema.write_text(json.dumps(module))
    root = _repo(tmp_path / "repo")

    initialized = _canon(root, schema, "init", "--schemas", "score")
    assert initialized.returncode == 0, _output(initialized)
    effort = _canon(
        root,
        schema,
        "create",
        "--type",
        "score:effort",
        "--subject",
        "alpha",
        "--set",
        'goal="Ship it"',
        "--set",
        "kind=deliver",
    )
    assert effort.returncode == 0, _output(effort)
    created = _canon(
        root,
        schema,
        "create",
        "--type",
        "score:position",
        "--subject",
        "here",
        "--set",
        'position="midway"',
        "--set",
        "scope=effort",
        "--set",
        "effort=alpha",
    )
    assert created.returncode == 0, _output(created)

    synced = _canon(root, SCORE_MODULE, "schemas", "sync")
    assert synced.returncode == 0, _output(synced)
    report = json.loads(synced.stdout)
    assert report["errors"] == []
    assert report["schemas"]["score"]["to"] == "2.11.0"

    project = open_store(root)
    assert project.store_path.resolve().is_relative_to(root.resolve())
    assert project.validate() == []
    record = project.resolve("score:position", "here")
    assert record["payload"]["position"] == "midway"
    validated = _canon(root, SCORE_MODULE, "validate")
    assert validated.returncode == 0, _output(validated)
    assert json.loads(validated.stdout)["status"] == "valid"

    again = _canon(
        root,
        SCORE_MODULE,
        "create",
        "--type",
        "score:position",
        "--subject",
        "later",
        "--set",
        'position="next"',
        "--set",
        "scope=effort",
        "--set",
        "effort=alpha",
    )
    assert again.returncode != 0
    assert "retired" in _output(again)
    with pytest.raises(ValidationError, match="is retired") as updated:
        project.update(record["id"], payload={"position": "changed"})
    assert updated.value.code == "retired_type"
