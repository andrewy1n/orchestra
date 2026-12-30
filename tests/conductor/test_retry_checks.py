from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import make_project, seed_effort
from test_levels_cli import BASE, _run, _start, _wait_done, created

from orchestra.conductor.verification.levels import run_trigger
from orchestra.conductor.verification.levels.records import new_check_run, write_check_runs
from orchestra.conductor.verification.levels.runner import CheckOutcome, Reuse
from orchestra.config.project_config import ProjectConfigError, load_project_config
from orchestra.tools import Git

__all__ = ["created"]

CHECK = "wobbly"


def _configure(
    root: Path,
    command: str,
    *,
    retries: str | None = "2",
    extra: str = "",
    trigger: str = "phase-verify",
) -> None:
    lines = [f"[checks.{CHECK}]", 'kind = "dynamic"', f"command = '{command}'"]
    if retries is not None:
        lines.append(f"retries = {retries}")
    body = BASE + "\n".join(lines) + f"\n{extra}\n"
    body += f'[levels.lvl]\ntrigger = "{trigger}"\nbudget = 60\nchecks = ["{CHECK}"]\n'
    (root / "orchestra.toml").write_text(body, encoding="utf-8")


def _passes_on(attempt: int) -> str:
    return f'echo x >> tries; test "$(wc -l < tries)" -ge {attempt}'


def _tries(root: Path) -> int:
    path = root / "tries"
    return len(path.read_text().splitlines()) if path.exists() else 0


def _only(root: Path, reuse: Reuse | None = None) -> CheckOutcome:
    (outcome,) = run_trigger(root, "land", "HEAD", base=None, reuse=reuse).outcomes
    return outcome


def test_retries_default_to_zero_and_run_once(tmp_path: Path) -> None:
    _configure(tmp_path, _passes_on(2), retries=None, trigger="land")
    assert load_project_config(tmp_path).checks[CHECK].retries == 0
    outcome = _only(tmp_path)
    assert (outcome.status, _tries(tmp_path)) == ("fail", 1)


def test_retries_are_declared_on_the_check(tmp_path: Path) -> None:
    _configure(tmp_path, "true", retries="3")
    assert load_project_config(tmp_path).checks[CHECK].retries == 3


@pytest.mark.parametrize(
    ("retries", "extra"),
    [("-1", ""), ('"2"', ""), ("true", ""), ("1", "deterministic = true")],
)
def test_retries_reject_a_bad_declaration(tmp_path: Path, retries: str, extra: str) -> None:
    _configure(tmp_path, "true", retries=retries, extra=extra)
    with pytest.raises(ProjectConfigError, match="retries"):
        load_project_config(tmp_path)


@pytest.mark.parametrize("winner", [1, 2, 3])
def test_any_attempt_that_passes_passes_the_check(tmp_path: Path, winner: int) -> None:
    _configure(tmp_path, _passes_on(winner), trigger="land")
    outcome = _only(tmp_path)
    assert (outcome.status, _tries(tmp_path), outcome.attempts) == ("pass", winner, winner)


def test_any_attempt_none_passing_fails_after_every_retry(tmp_path: Path) -> None:
    _configure(tmp_path, _passes_on(9), trigger="land")
    outcome = _only(tmp_path)
    assert (outcome.status, _tries(tmp_path), outcome.attempts) == ("fail", 3, 3)
    assert not outcome.flaky


def test_any_attempt_may_follow_a_timeout(tmp_path: Path) -> None:
    command = 'echo x >> tries; test "$(wc -l < tries)" -ge 2 || sleep 5'
    _configure(tmp_path, command, retries="1", extra="timeout = 1", trigger="land")
    outcome = _only(tmp_path)
    assert (outcome.status, outcome.timed_out, outcome.attempts) == ("pass", False, 2)


def test_any_attempt_may_follow_a_missing_sarif_report(tmp_path: Path) -> None:
    Git(tmp_path).run("init", "-q")
    report = '{"version":"2.1.0","runs":[{"results":[]}]}'
    command = f'echo x >> tries; test "$(wc -l < tries)" -ge 2 && echo "{report.replace(chr(34), chr(92) + chr(34))}" > {{sarif}}; true'
    _configure(
        tmp_path, command, retries="1", extra="sarif = true\nok_exit_codes = [0, 1]", trigger="land"
    )
    outcome = _only(tmp_path)
    assert (outcome.status, outcome.new_findings, outcome.attempts) == ("pass", 0, 2)


@pytest.mark.parametrize(("winner", "flaky"), [(1, False), (2, True)])
def test_flaky_marks_only_a_pass_that_needed_a_retry(
    tmp_path: Path, winner: int, flaky: bool
) -> None:
    _configure(tmp_path, _passes_on(winner), trigger="land")
    assert _only(tmp_path).flaky is flaky


def test_flaky_pass_is_written_on_the_collected_check_run(
    tmp_path: Path, capsys, created: list[dict]
) -> None:
    _configure(tmp_path, _passes_on(2))
    run_id = _start(tmp_path, capsys)
    _wait_done(tmp_path, run_id, capsys)
    argv = ["levels", "collect", "--cwd", str(tmp_path), "--run-id", run_id]
    _run([*argv, "--phase", "p1", "--effort", "e1"], capsys)
    (record,) = created
    assert record["payload"]["result"] == "pass"
    assert record["payload"]["attempt_count"] == 2
    assert record["payload"]["flaky"] is True


def test_flaky_fields_fit_the_store_schema(tmp_path: Path) -> None:
    project = make_project(tmp_path / "store")
    seed_effort(project)
    _configure(project.project_root, "true")
    (record,) = write_check_runs(
        project,
        [
            new_check_run(
                phase="p1",
                effort="alpha",
                check=load_project_config(project.project_root).checks[CHECK],
                trigger="land",
                levels=("lvl",),
                revision="rev",
                result="pass",
                attempts=2,
                flaky=True,
            )
        ],
    )
    assert (record["payload"]["attempt_count"], record["payload"]["flaky"]) == (2, True)


def test_reuse_never_looks_up_a_nondeterministic_result(tmp_path: Path) -> None:
    Git(tmp_path).run("init", "-q")
    _configure(tmp_path, "echo x >> tries", trigger="land")
    Git(tmp_path).run("add", "orchestra.toml")
    Git(tmp_path).run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "c")
    looked: list[str] = []

    def lookup(check_id: str) -> list:
        looked.append(check_id)
        return []

    outcome = _only(tmp_path, Reuse(lookup))
    assert (outcome.status, outcome.reused_from, looked, _tries(tmp_path)) == ("pass", None, [], 1)
