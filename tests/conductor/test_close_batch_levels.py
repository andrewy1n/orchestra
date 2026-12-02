from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from close_store_support import project_holding

from orchestra.canon.types import JsonObject
from orchestra.conductor.tasks.close import close_batch
from orchestra.conductor.tasks.close.task_close import CloseRefused

BASE = """\
[verify.stages]
task = ["unit"]
phase = ["unit"]
milestone = ["unit"]

[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

"""

REQUEST: dict[str, object] = {
    "subject": "demo",
    "effort": "evidence-layer",
    "work_item_id": "demo-item",
    "transition": "done",
    "acceptance_ids": [],
    "criteria": [],
}


def _check(check_id: str, command: str, gate: str) -> str:
    return f'[checks.{check_id}]\nkind = "static"\ncommand = \'{command}\'\ngate = "{gate}"\n\n'


def _git_init(root: Path) -> None:
    for args in (
        ["init", "-q"],
        ["add", "-A"],
        ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init"],
    ):
        subprocess.run(["git", *args], cwd=root, check=True)


def _repo(tmp_path: Path, checks: dict[str, tuple[str, str]]) -> Path:
    body = BASE
    for check_id, (command, gate) in checks.items():
        body += _check(check_id, command, gate)
    listed = ", ".join(f'"{c}"' for c in checks)
    body += f'[levels.task]\ntrigger = "task-close"\nbudget = 60\nchecks = [{listed}]\n'
    (tmp_path / "orchestra.toml").write_text(body, encoding="utf-8")
    _git_init(tmp_path)
    return tmp_path


def _batch(root: Path) -> list[JsonObject]:
    return close_batch.build_batch(REQUEST, project_holding([]), cwd=root)


def _check_runs(ops: list[JsonObject]) -> dict[str, JsonObject]:
    runs: dict[str, JsonObject] = {}
    for op in ops:
        payload = op.get("payload")
        if op.get("type") == "tuner:check-run" and isinstance(payload, dict):
            runs[str(payload.get("check"))] = payload
    return runs


def test_close_runs_every_check_in_task_close_levels(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"first": ("true", "block"), "second": ("true", "block")})
    ops = _batch(root)
    runs = _check_runs(ops)
    assert set(runs) == {"first", "second"}
    assert all(p["result"] == "pass" and p["trigger"] == "task-close" for p in runs.values())
    assert ops[-1]["type"] == "score:work-item"


def test_close_records_failed_advisory_check_and_proceeds(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"soft": ("exit 3", "advise"), "ok": ("true", "block")})
    ops = _batch(root)
    runs = _check_runs(ops)
    assert runs["soft"]["result"] == "fail"
    assert runs["ok"]["result"] == "pass"
    assert ops[-1]["transition"] == "done"


def test_close_blocking_failure_refuses_and_names_check(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"bad-check": ("exit 3", "block"), "ok": ("true", "block")})
    with pytest.raises(CloseRefused, match="bad-check"):
        _batch(root)


def test_close_without_task_close_levels_adds_no_check_runs(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(BASE, encoding="utf-8")
    ops = _batch(tmp_path)
    assert _check_runs(ops) == {}
    assert [op["type"] for op in ops] == ["score:work-item"]


def test_close_without_config_adds_no_check_runs(tmp_path: Path) -> None:
    ops = _batch(tmp_path)
    assert [op["type"] for op in ops] == ["score:work-item"]
