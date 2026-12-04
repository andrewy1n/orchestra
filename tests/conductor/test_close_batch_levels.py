from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from close_store_support import project_holding

from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.tasks.close import close_batch
from orchestra.conductor.tasks.close.task_close import CloseRefused

BASE = """\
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


PHASE: Record = {
    "id": "rec-6f1f2a52-3a5e-4f43-9d0a-0d8f0f6d1a11",
    "record_type": "score:phase",
    "subject": "demo-phase",
    "payload": {"title": "Demo", "ordinal": 1, "effort": "evidence-layer"},
    "lifecycle_state": "planned",
    "relationships": {},
    "revision": "sha256:test",
    "recorded_at": "2026-01-01T00:00:00+00:00",
    "body": "## Landing\n\n- Base: `main`\n",
}


WORK_ITEM: Record = {
    "id": "rec-7a2f3b63-4b6f-4f54-8e1b-1e9f1a7e2b22",
    "record_type": "score:work-item",
    "subject": "demo",
    "payload": {
        "title": "Demo",
        "assignee": "",
        "phase": "demo-phase",
        "effort": "evidence-layer",
    },
    "lifecycle_state": "in_progress",
    "relationships": {},
    "revision": "sha256:test",
    "recorded_at": "2026-01-01T00:00:00+00:00",
    "body": "",
}


def _batch(root: Path) -> list[JsonObject]:
    return close_batch.build_batch(REQUEST, project_holding([PHASE, WORK_ITEM]), cwd=root)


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


def _refusal_ops(root: Path) -> list[JsonObject]:
    with pytest.raises(CloseRefused) as caught:
        _batch(root)
    return list(getattr(caught.value, "check_run_ops", []))


def _assert_records_without_transition(ops: list[JsonObject], checks: set[str]) -> None:
    assert [op["type"] for op in ops] == ["tuner:check-run"] * len(checks)
    assert set(_check_runs(ops)) == checks


def test_close_blocking_failure_records_every_check_run(tmp_path: Path) -> None:
    root = _repo(tmp_path, {"bad-check": ("exit 3", "block"), "ok": ("true", "block")})
    ops = _refusal_ops(root)
    _assert_records_without_transition(ops, {"bad-check", "ok"})
    runs = _check_runs(ops)
    assert runs["bad-check"]["result"] == "fail"
    assert runs["bad-check"]["exit_code"] == 3
    assert runs["ok"]["result"] == "pass"


def test_close_blocking_timeout_records_timed_out_check_run(tmp_path: Path) -> None:
    body = BASE + (
        '[checks.slow]\nkind = "static"\ncommand = \'sleep 5\'\ngate = "block"\ntimeout = 1\n\n'
        + _check("ok", "true", "block")
        + '[levels.task]\ntrigger = "task-close"\nbudget = 60\nchecks = ["slow", "ok"]\n'
    )
    (tmp_path / "orchestra.toml").write_text(body, encoding="utf-8")
    _git_init(tmp_path)
    with pytest.raises(CloseRefused, match="slow"):
        _batch(tmp_path)
    ops = _refusal_ops(tmp_path)
    _assert_records_without_transition(ops, {"slow", "ok"})
    slow = _check_runs(ops)["slow"]
    assert slow["result"] == "fail"
    assert slow["timed_out"] is True
    assert slow["exit_code"] == 124


def test_close_batch_command_writes_check_runs_when_blocking_check_refuses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = _repo(tmp_path, {"bad-check": ("exit 3", "block"), "ok": ("true", "block")})
    request = root / "request.json"
    request.write_text(json.dumps(REQUEST), encoding="utf-8")
    out = root / "close.ndjson"
    monkeypatch.chdir(root)
    code = close_batch.main(
        ["--input", str(request), "--out", str(out), "--cwd", str(root)],
        workspace=lambda: SimpleNamespace(open=lambda: project_holding([PHASE, WORK_ITEM])),  # type: ignore[arg-type]
    )
    assert code == 2
    assert "bad-check" in capsys.readouterr().err
    assert out.is_file(), "refused close wrote no batch"
    ops = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    _assert_records_without_transition(ops, {"bad-check", "ok"})


def test_close_without_task_close_levels_adds_no_check_runs(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(BASE, encoding="utf-8")
    ops = _batch(tmp_path)
    assert _check_runs(ops) == {}
    assert [op["type"] for op in ops] == ["score:work-item"]


def test_close_without_config_adds_no_check_runs(tmp_path: Path) -> None:
    ops = _batch(tmp_path)
    assert [op["type"] for op in ops] == ["score:work-item"]
