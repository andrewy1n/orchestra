from __future__ import annotations

import json
import time
from collections.abc import Sequence
from pathlib import Path
from types import SimpleNamespace

import pytest

from orchestra import cli
from orchestra.canon.project import NewEvent
from orchestra.canon.workspace import Workspace
from orchestra.conductor.verification.levels.job import run_dir

REVIEW_PASS = """\
verdict: PASS
findings: []
integration:
  interfaces: levels cli
  assumptions: none
  invariants: parent writes records
  conflicts:
"""

BASE = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

"""

SLEEP_SECONDS = 3


def _write_config(root: Path, checks: dict[str, str], extra: str = "") -> None:
    body = BASE
    for check_id, command in checks.items():
        body += f"[checks.{check_id}]\nkind = \"static\"\ncommand = '{command}'\n\n"
    listed = ", ".join(f'"{c}"' for c in checks)
    body += f'[levels.phase]\ntrigger = "phase-verify"\nbudget = 60\nchecks = [{listed}]\n\n'
    (root / "orchestra.toml").write_text(body + extra, encoding="utf-8")


def _run(argv: list[str], capsys) -> tuple[int, dict, str]:
    code = cli.main(argv)
    out, err = capsys.readouterr()
    return code, (json.loads(out) if out.strip() else {}), err


def _start(root: Path, capsys) -> str:
    code, doc, err = _run(
        [
            "levels",
            "start",
            "--cwd",
            str(root),
            "--trigger",
            "phase-verify",
            "--revision",
            "rev1",
            "--base",
            "main",
        ],
        capsys,
    )
    assert code == 0, err
    assert doc["run_id"]
    return doc["run_id"]


def _poll(root: Path, run_id: str, capsys) -> tuple[int, dict, str]:
    return _run(["levels", "poll", "--cwd", str(root), "--run-id", run_id], capsys)


def _wait_done(
    root: Path, run_id: str, capsys: pytest.CaptureFixture[str], timeout: float = 20.0
) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        _code, doc, _ = _poll(root, run_id, capsys)
        if doc.get("state") == "done":
            return doc
        time.sleep(0.1)
    log = run_dir(root, run_id) / "worker.log"
    try:
        log_text = log.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        pytest.fail(f"levels run did not finish\nCould not read worker.log: {error}")
    pytest.fail(f"levels run did not finish\n{log_text}")


@pytest.fixture
def created(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[dict]:
    records: list[dict] = []

    class _Project:
        project_root = tmp_path

        def probe_records(self) -> None:
            return None

        def list(self, record_type: str) -> list[dict]:
            return []

        def append(self, record_type: str, events: Sequence[NewEvent]) -> list[dict]:
            start = len(records)
            records.extend({"record_type": record_type, **event._asdict()} for event in events)
            return [
                {"id": f"rec-{number}", "subject": event.subject}
                for number, event in enumerate(events, start + 1)
            ]

    monkeypatch.setattr(
        Workspace,
        "resolve",
        classmethod(lambda cls, start, store=None, access=None: SimpleNamespace(open=_Project)),
    )
    return records


def test_start_returns_before_checks_finish(tmp_path: Path, capsys) -> None:
    _write_config(tmp_path, {"slow": f"sleep {SLEEP_SECONDS}"})
    run_id = _start(tmp_path, capsys)
    code, doc, _ = _poll(tmp_path, run_id, capsys)
    assert doc["state"] == "running"
    assert code == 3
    _run(["levels", "cancel", "--cwd", str(tmp_path), "--run-id", run_id], capsys)


def test_poll_reports_running_then_done(tmp_path: Path, capsys) -> None:
    _write_config(tmp_path, {"slow": "sleep 1"})
    run_id = _start(tmp_path, capsys)
    code, doc, _ = _poll(tmp_path, run_id, capsys)
    assert doc["state"] == "running"
    assert code == 3
    done = _wait_done(tmp_path, run_id, capsys)
    assert done["state"] == "done"


def test_collect_returns_every_result(tmp_path: Path, capsys, created: list[dict]) -> None:
    _write_config(tmp_path, {"first": "true", "second": "exit 2", "third": "true"})
    run_id = _start(tmp_path, capsys)
    _wait_done(tmp_path, run_id, capsys)
    code, doc, err = _run(
        [
            "levels",
            "collect",
            "--cwd",
            str(tmp_path),
            "--run-id",
            run_id,
            "--phase",
            "p1",
            "--effort",
            "e1",
        ],
        capsys,
    )
    results = {r["check_id"]: r["status"] for r in doc["results"]}
    assert results == {"first": "pass", "second": "fail", "third": "pass"}
    assert code == 1, err
    assert len(created) == 3


def test_cancel_stops_a_run(tmp_path: Path, capsys) -> None:
    _write_config(tmp_path, {"slow": "sleep 30", "after": "true"})
    run_id = _start(tmp_path, capsys)
    code, _doc, _ = _run(["levels", "cancel", "--cwd", str(tmp_path), "--run-id", run_id], capsys)
    assert code == 0
    done = _wait_done(tmp_path, run_id, capsys)
    assert done["reason"] == "cancelled"
    statuses = {r["check_id"]: r["status"] for r in done.get("results", [])}
    assert statuses.get("after") != "pass"


def test_record_runs_input_plugin_and_writes_check_run(
    tmp_path: Path, capsys, created: list[dict]
) -> None:
    extra = '[checks.review]\nkind = "review"\nplugin = "review"\n\n'
    _write_config(tmp_path, {"lint": "true"}, extra)
    config = (tmp_path / "orchestra.toml").read_text(encoding="utf-8")
    config = config.replace('checks = ["lint"]', 'checks = ["lint", "review"]')
    (tmp_path / "orchestra.toml").write_text(config, encoding="utf-8")
    reviewer_output = tmp_path / "review.txt"
    reviewer_output.write_text(REVIEW_PASS, encoding="utf-8")
    code, doc, err = _run(
        [
            "levels",
            "record",
            "--cwd",
            str(tmp_path),
            "--check",
            "review",
            "--input",
            str(reviewer_output),
            "--trigger",
            "phase-verify",
            "--phase",
            "p1",
            "--effort",
            "e1",
            "--revision",
            "rev1",
        ],
        capsys,
    )
    assert code == 0, err
    assert doc["ok"] is True
    assert len(created) == 1
    payload = created[0]["payload"]
    assert payload["check"] == "review"
    assert payload["result"] == "pass"


def test_run_executes_trigger_inline(tmp_path: Path, capsys) -> None:
    _write_config(tmp_path, {"ok": "true", "bad": "exit 3"})
    code, doc, _ = _run(
        [
            "levels",
            "run",
            "--cwd",
            str(tmp_path),
            "--trigger",
            "phase-verify",
            "--revision",
            "rev1",
            "--base",
            "main",
        ],
        capsys,
    )
    results = {r["check_id"]: r["status"] for r in doc["results"]}
    assert results == {"ok": "pass", "bad": "fail"}
    assert code == 1


def test_run_prints_the_output_of_a_failed_check(tmp_path: Path, capsys) -> None:
    _write_config(tmp_path, {"ok": "echo quiet", "bad": "echo why-it-failed; exit 3"})
    code, _doc, err = _run_phase_verify(tmp_path, capsys)
    assert code == 1
    assert "bad: fail" in err
    assert "why-it-failed" in err
    assert "quiet" not in err


def _run_phase_verify(root: Path, capsys) -> tuple[int, dict, str]:
    return _run(
        [
            "levels",
            "run",
            "--cwd",
            str(root),
            "--trigger",
            "phase-verify",
            "--revision",
            "rev1",
            "--base",
            "main",
        ],
        capsys,
    )


def test_run_warns_blocking_unreached(tmp_path: Path, capsys) -> None:
    extra = (
        '[checks.stray]\nkind = "static"\ncommand = "true"\ngate = "block"\n\n'
        '[levels.task]\ntrigger = "task-close"\nbudget = 60\nchecks = ["stray"]\n\n'
    )
    _write_config(tmp_path, {"ok": "true"}, extra)
    code, doc, err = _run_phase_verify(tmp_path, capsys)
    assert code == 0
    warning = "blocking check stray is in no level bound to land or phase-verify"
    assert doc["warnings"] == [warning]
    assert warning in err


def test_run_does_not_warn_about_an_advisory_check_in_no_level(tmp_path: Path, capsys) -> None:
    extra = '[checks.spare]\nkind = "static"\ncommand = "true"\ndisposition = "advise"\n\n'
    _write_config(tmp_path, {"ok": "true"}, extra)
    code, doc, _ = _run_phase_verify(tmp_path, capsys)
    assert (code, doc["warnings"]) == (0, [])


def test_run_warns_unfired_trigger(tmp_path: Path, capsys) -> None:
    extra = '[levels.hook]\ntrigger = "schedule"\narea = "levels"\nbudget = 60\nchecks = ["ok"]\n\n'
    _write_config(tmp_path, {"ok": "true"}, extra)
    code, doc, err = _run_phase_verify(tmp_path, capsys)
    assert code == 0
    assert doc["warnings"] == ["level hook binds to trigger schedule, which is not fired yet"]
    assert "level hook binds to trigger schedule, which is not fired yet" in err


def test_start_warns_unfired_trigger(tmp_path: Path, capsys) -> None:
    extra = '[levels.hook]\ntrigger = "schedule"\narea = "levels"\nbudget = 60\nchecks = ["ok"]\n\n'
    _write_config(tmp_path, {"ok": "true"}, extra)
    code, doc, err = _run(
        [
            "levels",
            "start",
            "--cwd",
            str(tmp_path),
            "--trigger",
            "phase-verify",
            "--revision",
            "r",
            "--base",
            "main",
        ],
        capsys,
    )
    assert code == 0
    assert doc["warnings"] == ["level hook binds to trigger schedule, which is not fired yet"]
    assert "level hook binds to trigger schedule, which is not fired yet" in err
    _run(["levels", "cancel", "--cwd", str(tmp_path), "--run-id", doc["run_id"]], capsys)


def test_parity_warns_unfired_trigger(tmp_path: Path, capsys) -> None:
    extra = '[levels.hook]\ntrigger = "schedule"\narea = "levels"\nbudget = 60\nchecks = ["ok"]\n\n'
    _write_config(tmp_path, {"ok": "true"}, extra)
    _code, doc, err = _run(["levels", "parity", "--cwd", str(tmp_path)], capsys)
    assert doc["warnings"] == ["level hook binds to trigger schedule, which is not fired yet"]
    assert "level hook binds to trigger schedule, which is not fired yet" in err
