from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from orchestra.conductor.landing.ci_checks import (
    Check,
    CheckList,
    CheckListError,
    load_checks,
    run_checks,
)

PYTHON = "3.10"


class Recorder:
    def __init__(self, failing: frozenset[str] = frozenset()) -> None:
        self.calls: list[tuple[str, Path, Mapping[str, str]]] = []
        self.failing = failing

    def __call__(
        self, command: str, *, cwd: Path, env: Mapping[str, str]
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append((command, cwd, dict(env)))
        code = 1 if command in self.failing else 0
        return subprocess.CompletedProcess(command, code, "", "")


def _checks(*checks: Check) -> CheckList:
    return CheckList(python=PYTHON, checks=tuple(checks))


def _commands(calls: Sequence[tuple[str, Path, Mapping[str, str]]]) -> list[str]:
    return [command for command, _, _ in calls]


def test_run_checks_runs_every_command_in_order(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    checks = _checks(
        Check("first", "echo first >> order.txt"),
        Check("second", "echo second >> order.txt"),
        Check("third", "echo third >> order.txt"),
    )

    failures = run_checks(tmp_path, checks)

    assert failures == []
    assert (tmp_path / "order.txt").read_text(encoding="utf-8").split() == [
        "first",
        "second",
        "third",
    ]
    capfd.readouterr()


def test_run_checks_runs_every_command_in_order_with_recording_runner(tmp_path: Path) -> None:
    recorder = Recorder()
    checks = _checks(Check("a", "cmd-a"), Check("b", "cmd-b"), Check("c", "cmd-c"))

    run_checks(tmp_path, checks, runner=recorder)

    assert _commands(recorder.calls) == ["cmd-a", "cmd-b", "cmd-c"]


def test_run_checks_runs_each_command_in_its_check_cwd(tmp_path: Path) -> None:
    recorder = Recorder()
    checks = _checks(Check("root", "cmd-root"), Check("sub", "cmd-sub", cwd="web/app"))

    run_checks(tmp_path, checks, runner=recorder)

    assert [cwd for _, cwd, _ in recorder.calls] == [tmp_path, tmp_path / "web/app"]


def test_run_checks_runs_every_command_in_order_after_a_failure(tmp_path: Path) -> None:
    recorder = Recorder(failing=frozenset({"cmd-a"}))
    checks = _checks(Check("a", "cmd-a"), Check("b", "cmd-b"))

    failures = run_checks(tmp_path, checks, runner=recorder)

    assert _commands(recorder.calls) == ["cmd-a", "cmd-b"]
    assert failures == ["a"]


def test_run_checks_returns_names_of_failing_checks(tmp_path: Path) -> None:
    recorder = Recorder(failing=frozenset({"cmd-a", "cmd-c"}))
    checks = _checks(Check("a", "cmd-a"), Check("b", "cmd-b"), Check("c", "cmd-c"))

    assert run_checks(tmp_path, checks, runner=recorder) == ["a", "c"]


def test_run_checks_sets_uv_python_to_the_list_python(tmp_path: Path) -> None:
    recorder = Recorder()
    checks = _checks(Check("a", "cmd-a"), Check("b", "cmd-b"))

    run_checks(tmp_path, checks, runner=recorder)

    assert [env["UV_PYTHON"] for _, _, env in recorder.calls] == [PYTHON, PYTHON]


def test_run_checks_overrides_an_inherited_uv_python(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("UV_PYTHON", "3.99")
    recorder = Recorder()

    run_checks(tmp_path, _checks(Check("a", "cmd-a")), runner=recorder)

    assert recorder.calls[0][2]["UV_PYTHON"] == PYTHON
    assert recorder.calls[0][2]["PATH"] == os.environ["PATH"]


def test_run_checks_prints_ci_python_minor_first(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    checks = _checks(Check("a", "echo output-a"), Check("b", "echo output-b"))

    run_checks(tmp_path, checks)

    lines = capfd.readouterr().out.splitlines()
    assert lines[0] == f"ci python {PYTHON}"
    assert "output-a" in lines
    assert "output-b" in lines


def test_run_checks_ci_python_minor_reaches_the_command_environment(
    tmp_path: Path, capfd: pytest.CaptureFixture[str]
) -> None:
    run_checks(tmp_path, _checks(Check("env", 'echo "uv=$UV_PYTHON"')))

    assert "uv=3.10" in capfd.readouterr().out.splitlines()


def test_timeout_fails_naming_the_check(tmp_path: Path, capfd: pytest.CaptureFixture[str]) -> None:
    checks = _checks(
        Check("slow-check", "sleep 5", timeout=1),
        Check("after", "echo after-ran"),
    )

    failures = run_checks(tmp_path, checks)

    captured = capfd.readouterr()
    output = captured.out + captured.err
    assert failures == ["slow-check"]
    assert "slow-check" in output
    assert "1" in output
    assert "timed out" in output.lower() or "timeout" in output.lower()
    assert "after-ran" in output


@pytest.mark.parametrize("value", ["0", "-5", '"10"', "1.5", "true"])
def test_timeout_must_be_a_positive_integer_in_the_list(tmp_path: Path, value: str) -> None:
    path = tmp_path / "ci-checks.toml"
    path.write_text(
        f'python = "3.10"\n[[check]]\nname = "a"\ncommand = "true"\ntimeout = {value}\n',
        encoding="utf-8",
    )

    with pytest.raises(CheckListError, match="timeout"):
        load_checks(path)


def test_missing_toml_parser_names_the_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "ci-checks.toml"
    path.write_text('python = "3.10"\n', encoding="utf-8")
    monkeypatch.setattr(sys, "version_info", (3, 10, 0, "final", 0))
    monkeypatch.setitem(sys.modules, "tomli", None)
    monkeypatch.setitem(sys.modules, "tomllib", None)

    with pytest.raises(CheckListError, match="tomli"):
        load_checks(path)
