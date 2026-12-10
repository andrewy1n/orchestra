from __future__ import annotations

from pathlib import Path
from typing import NoReturn

from orchestra.conductor.verification.levels import TriggerRun, run_trigger

BASE = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

"""


def _write(root: Path, body: str) -> None:
    (root / "orchestra.toml").write_text(BASE + body, encoding="utf-8")


def _check(
    check_id: str,
    command: str,
    *,
    gate: str | None = None,
    timeout: int | None = None,
    cwd: str | None = None,
) -> str:
    lines = [f"[checks.{check_id}]", 'kind = "static"', f"command = '{command}'"]
    if gate:
        lines.append(f'gate = "{gate}"')
    if timeout:
        lines.append(f"timeout = {timeout}")
    if cwd:
        lines.append(f'cwd = "{cwd}"')
    return "\n".join(lines) + "\n\n"


def _level(name: str, trigger: str, checks: list[str], budget: int = 60) -> str:
    listed = ", ".join(f'"{c}"' for c in checks)
    return f'[levels.{name}]\ntrigger = "{trigger}"\nbudget = {budget}\nchecks = [{listed}]\n\n'


def _outcome(run: TriggerRun, check_id: str):
    matches = [o for o in run.outcomes if o.check_id == check_id]
    assert len(matches) == 1
    return matches[0]


def test_passing_check_reports_pass(tmp_path: Path) -> None:
    _write(tmp_path, _check("ok", "true") + _level("task", "task-close", ["ok"]))
    run = run_trigger(tmp_path, "task-close", "rev1", base="main")
    outcome = _outcome(run, "ok")
    assert outcome.status == "pass"
    assert outcome.exit_code == 0
    assert not run.blocked


def test_failing_blocking_check_blocks(tmp_path: Path) -> None:
    _write(tmp_path, _check("bad", "exit 3") + _level("task", "task-close", ["bad"]))
    run = run_trigger(tmp_path, "task-close", "rev1", base="main")
    outcome = _outcome(run, "bad")
    assert outcome.status == "fail"
    assert outcome.exit_code == 3
    assert run.blocked


def test_check_runs_in_its_cwd(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    _write(
        tmp_path,
        _check("where", "pwd > where.txt", cwd="sub") + _level("task", "task-close", ["where"]),
    )
    run_trigger(tmp_path, "task-close", "rev1", base="main")
    assert (tmp_path / "sub" / "where.txt").read_text().strip() == str((tmp_path / "sub").resolve())


def test_timeout_records_fail_with_timed_out_and_exit_124(tmp_path: Path) -> None:
    _write(
        tmp_path,
        _check("slow", "sleep 5", timeout=1) + _level("phase", "phase-verify", ["slow"]),
    )
    run = run_trigger(tmp_path, "phase-verify", "rev1", base="main")
    outcome = _outcome(run, "slow")
    assert outcome.status == "timeout"
    assert outcome.timed_out is True
    assert outcome.exit_code == 124


def test_blocking_timeout_blocks_like_failure(tmp_path: Path) -> None:
    _write(
        tmp_path,
        _check("slow", "sleep 5", timeout=1) + _level("phase", "phase-verify", ["slow"]),
    )
    assert run_trigger(tmp_path, "phase-verify", "rev1", base="main").blocked


def test_advisory_failure_is_reported_and_does_not_block(tmp_path: Path) -> None:
    _write(
        tmp_path,
        _check("soft", "exit 1", gate="advise")
        + _check("ok", "true")
        + _level("phase", "phase-verify", ["soft", "ok"]),
    )
    run = run_trigger(tmp_path, "phase-verify", "rev1", base="main")
    soft = _outcome(run, "soft")
    assert soft.status == "fail"
    assert soft.gate == "advise"
    assert _outcome(run, "ok").status == "pass"
    assert not run.blocked


def test_advisory_timeout_does_not_block(tmp_path: Path) -> None:
    _write(
        tmp_path,
        _check("soft", "sleep 5", gate="advise", timeout=1)
        + _level("phase", "phase-verify", ["soft"]),
    )
    run = run_trigger(tmp_path, "phase-verify", "rev1", base="main")
    assert _outcome(run, "soft").status == "timeout"
    assert not run.blocked


def test_level_over_budget_is_reported_and_result_unchanged(tmp_path: Path) -> None:
    _write(
        tmp_path,
        _check("nap", "sleep 2") + _level("task", "task-close", ["nap"], budget=1),
    )
    run = run_trigger(tmp_path, "task-close", "rev1", base="main")
    (timing,) = run.levels
    assert timing.name == "task"
    assert timing.budget_s == 1
    assert timing.duration_s >= 2
    assert timing.over_budget is True
    assert _outcome(run, "nap").status == "pass"
    assert not run.blocked


def test_level_within_budget_is_not_flagged(tmp_path: Path) -> None:
    _write(tmp_path, _check("ok", "true") + _level("task", "task-close", ["ok"], budget=60))
    (timing,) = run_trigger(tmp_path, "task-close", "rev1", base="main").levels
    assert timing.over_budget is False


def test_land_sets_uv_python_from_ci_python(tmp_path: Path) -> None:
    _write(
        tmp_path,
        '[ci]\npython = "3.13"\n\n'
        + _check("py", 'printf %s "$UV_PYTHON" > py.txt')
        + _level("land", "land", ["py"]),
    )
    run_trigger(tmp_path, "land", "rev1", base=None)
    assert (tmp_path / "py.txt").read_text() == "3.13"


def test_ci_python_is_not_set_for_other_triggers(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("UV_PYTHON", raising=False)
    _write(
        tmp_path,
        '[ci]\npython = "3.13"\n\n'
        + _check("py", 'printf %s "${UV_PYTHON-unset}" > py.txt')
        + _level("task", "task-close", ["py"]),
    )
    run_trigger(tmp_path, "task-close", "rev1", base="main")
    assert (tmp_path / "py.txt").read_text() == "unset"


def test_crashed_runner_fails_closed(tmp_path: Path) -> None:
    _write(tmp_path, _check("boom", "true") + _level("task", "task-close", ["boom"]))

    def crash(*_args: object, **_kwargs: object) -> NoReturn:
        raise RuntimeError("runner exploded")

    run = run_trigger(tmp_path, "task-close", "rev1", base="main", runner=crash)
    outcome = _outcome(run, "boom")
    assert outcome.status == "fail"
    assert run.blocked


def test_check_with_no_selected_level_runs_nothing(tmp_path: Path) -> None:
    _write(tmp_path, _check("ok", "true") + _level("task", "task-close", ["ok"]))
    run = run_trigger(tmp_path, "land", "rev1", base=None)
    assert run.outcomes == ()
    assert not run.blocked


def test_a_failing_command_check_keeps_its_output(tmp_path: Path) -> None:
    command = "echo to-stdout; echo to-stderr >&2; exit 1"
    _write(tmp_path, _check("bad", command) + _level("task", "task-close", ["bad"]))
    run = run_trigger(tmp_path, "task-close", "rev1", base="main")
    assert _outcome(run, "bad").output_tail == "to-stdout\nto-stderr\n"


def test_a_passing_command_check_keeps_no_output(tmp_path: Path) -> None:
    _write(tmp_path, _check("ok", "echo noise") + _level("task", "task-close", ["ok"]))
    run = run_trigger(tmp_path, "task-close", "rev1", base="main")
    assert _outcome(run, "ok").output_tail == ""


def test_long_output_keeps_the_end_of_both_streams(tmp_path: Path) -> None:
    command = "printf %09000d 0; echo OUT-END; printf %09000d 0 >&2; echo ERR-END >&2; exit 1"
    _write(tmp_path, _check("bad", command) + _level("task", "task-close", ["bad"]))
    tail = _outcome(run_trigger(tmp_path, "task-close", "rev1", base="main"), "bad").output_tail
    assert len(tail) == 4000
    assert "OUT-END\n" in tail
    assert tail.endswith("ERR-END\n")
