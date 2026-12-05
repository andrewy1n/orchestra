from __future__ import annotations

import inspect
import json
import os
import signal
import subprocess
from pathlib import Path

import pytest
from close_store_support import project_holding

from orchestra import cli
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.tasks.close import close_batch
from orchestra.conductor.tasks.close.task_close import CloseRefused
from orchestra.conductor.verification.levels import job, run_trigger, worker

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


class _Done:
    returncode = 0


class _Recorder:
    def __init__(self) -> None:
        self.commands: list[str] = []

    def __call__(self, command: str, **_kwargs: object) -> _Done:
        self.commands.append(command)
        return _Done()


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def _config(root: Path, command: str, trigger: str, gate: str = "block") -> None:
    body = (
        BASE
        + f'[checks.lint]\nkind = "static"\ncommand = \'{command}\'\nscope = ["**/*.py"]\n'
        + f'gate = "{gate}"\n\n'
        + f'[levels.lvl]\ntrigger = "{trigger}"\nbudget = 60\nchecks = ["lint"]\n'
    )
    (root / "orchestra.toml").write_text(body, encoding="utf-8")


def _init(root: Path, trunk: str, seed: dict[str, str]) -> None:
    _git(root, "init", "-q", "-b", trunk)
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    for name, text in seed.items():
        (root / name).write_text(text, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "seed")


def _branch_with(root: Path, changed: dict[str, str], deleted: list[str]) -> None:
    _git(root, "checkout", "-q", "-b", "feature")
    for name, text in changed.items():
        (root / name).write_text(text, encoding="utf-8")
    for name in deleted:
        (root / name).unlink()
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "change")


def _phase(body: str) -> Record:
    return {
        "id": "rec-6f1f2a52-3a5e-4f43-9d0a-0d8f0f6d1a11",
        "record_type": "score:phase",
        "subject": "demo-phase",
        "payload": {"title": "Demo", "ordinal": 1, "effort": "evidence-layer"},
        "lifecycle_state": "planned",
        "relationships": {},
        "revision": "sha256:test",
        "recorded_at": "2026-01-01T00:00:00+00:00",
        "body": body,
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


def _landing(base: str | None) -> str:
    lines = ["## Landing", "", "- Branch: `phase/demo`"]
    if base is not None:
        lines.append(f"- Base: `{base}`")
    return "\n".join(lines) + "\n"


def _batch(root: Path, body: str) -> list[JsonObject]:
    return close_batch.build_batch(REQUEST, project_holding([_phase(body), WORK_ITEM]), cwd=root)


def _runs(ops: list[JsonObject]) -> dict[str, JsonObject]:
    runs: dict[str, JsonObject] = {}
    for op in ops:
        payload = op.get("payload")
        if op.get("type") == "tuner:check-run" and isinstance(payload, dict):
            runs[str(payload.get("check"))] = payload
    return runs


def test_run_trigger_requires_base() -> None:
    assert inspect.signature(run_trigger).parameters["base"].default is inspect.Parameter.empty


def test_job_start_requires_base() -> None:
    assert inspect.signature(job.start).parameters["base"].default is inspect.Parameter.empty


def test_phase_landing_base_release_is_the_diff_base(tmp_path: Path) -> None:
    _init(tmp_path, "release", {"seed.txt": "seed"})
    _config(tmp_path, "echo {files}", "task-close")
    _branch_with(tmp_path, {"a.py": "x"}, [])
    ops = _batch(tmp_path, _landing("release"))
    run = _runs(ops)["lint"]
    assert run["result"] == "pass"
    assert run.get("skip_reason") is None


def test_repo_without_local_main_still_runs_scoped_checks(tmp_path: Path) -> None:
    _init(tmp_path, "trunk", {"seed.txt": "seed"})
    _config(tmp_path, "echo {files}", "task-close")
    _branch_with(tmp_path, {"a.py": "x"}, [])
    run = _runs(_batch(tmp_path, _landing("trunk")))["lint"]
    assert run["result"] == "pass"


def test_missing_landing_base_is_an_explicit_failure(tmp_path: Path) -> None:
    _init(tmp_path, "main", {"seed.txt": "seed"})
    _config(tmp_path, "echo {files}", "task-close")
    _branch_with(tmp_path, {"a.py": "x"}, [])
    with pytest.raises(CloseRefused, match="base"):
        _batch(tmp_path, _landing(None))


def test_staged_deletion_is_excluded_from_files(tmp_path: Path) -> None:
    _init(tmp_path, "main", {"foo.py": "old", "bar.py": "old"})
    _config(tmp_path, "lint {files}", "commit")
    _git(tmp_path, "rm", "-q", "foo.py")
    (tmp_path / "bar.py").write_text("new", encoding="utf-8")
    _git(tmp_path, "add", "bar.py")
    recorder = _Recorder()
    run_trigger(tmp_path, "commit", "rev1", runner=recorder, base="main")
    assert len(recorder.commands) == 1
    assert "bar.py" in recorder.commands[0]
    assert "foo.py" not in recorder.commands[0]


def test_deleted_path_is_excluded_from_base_diff(tmp_path: Path) -> None:
    _init(tmp_path, "main", {"foo.py": "old", "bar.py": "old"})
    _config(tmp_path, "echo {files}", "task-close")
    _branch_with(tmp_path, {"bar.py": "new"}, ["foo.py"])
    recorder = _Recorder()
    run_trigger(tmp_path, "task-close", "rev1", runner=recorder, base="main")
    assert len(recorder.commands) == 1
    assert "foo.py" not in recorder.commands[0]


def test_deletion_only_change_records_skip(tmp_path: Path) -> None:
    _init(tmp_path, "main", {"foo.py": "old"})
    _config(tmp_path, "echo {files}", "task-close")
    _branch_with(tmp_path, {}, ["foo.py"])
    recorder = _Recorder()
    finished = run_trigger(tmp_path, "task-close", "rev1", runner=recorder, base="main")
    assert [o.status for o in finished.outcomes] == ["skip"]
    assert recorder.commands == []


def test_fail_outcome_writes_no_skip_reason(tmp_path: Path) -> None:
    _init(tmp_path, "main", {"seed.txt": "seed"})
    _config(tmp_path, "exit 3", "task-close", gate="advise")
    _branch_with(tmp_path, {"a.py": "x"}, [])
    run = _runs(_batch(tmp_path, _landing("main")))["lint"]
    assert run["result"] == "fail"
    assert run.get("skip_reason") is None


def test_unreachable_base_fail_writes_no_skip_reason(tmp_path: Path) -> None:
    _init(tmp_path, "main", {"seed.txt": "seed"})
    _config(tmp_path, "echo {files}", "task-close", gate="advise")
    _branch_with(tmp_path, {"a.py": "x"}, [])
    run = _runs(_batch(tmp_path, _landing("no-such-ref")))["lint"]
    assert run["result"] == "fail"
    assert run.get("skip_reason") is None


def test_worker_rejects_request_without_base(tmp_path: Path) -> None:
    _init(tmp_path, "main", {"seed.txt": "seed"})
    _config(tmp_path, "true", "task-close")
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    (run_dir / "request.json").write_text(
        json.dumps(
            {"run_id": "r1", "root": str(tmp_path), "trigger": "task-close", "revision": "rev1"}
        ),
        encoding="utf-8",
    )
    read_end, write_end = os.pipe()
    handler = signal.getsignal(signal.SIGTERM)
    try:
        worker.run(run_dir, write_end)
    finally:
        signal.signal(signal.SIGTERM, handler)
        os.close(read_end)
    result = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
    assert result["reason"] != "completed"


def test_levels_run_without_base_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _init(tmp_path, "main", {"seed.txt": "seed"})
    _config(tmp_path, "true", "phase-verify")
    code = cli.main(
        ["levels", "run", "--cwd", str(tmp_path), "--trigger", "phase-verify", "--revision", "rev1"]
    )
    out, _err = capsys.readouterr()
    assert code != 0
    assert not out.strip()
