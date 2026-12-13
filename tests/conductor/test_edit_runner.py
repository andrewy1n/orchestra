from __future__ import annotations

import os
import shlex
import signal
import time
import tracemalloc
from pathlib import Path

import pytest
from canon_support import make_project

from orchestra.canon.project import Project
from orchestra.conductor.verification.levels import run_trigger
from orchestra.conductor.verification.levels.edit import CANCELLED, OUTPUT_TAIL_LIMIT, run_edit
from orchestra.conductor.verification.levels.runner import CheckOutcome, TriggerRun
from orchestra.conductor.verification.levels.worker import outcome_to_json
from orchestra.tools import Git
from orchestra.tuner.catalog import FIRED_TRIGGERS

BASE = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

"""
PROMPT_RETURN_S = 15.0
PEAK_MEMORY_BYTES = 5_000_000


def _check(
    check_id: str,
    command: str,
    *,
    scope: list[str] | None = None,
    timeout: int | None = None,
) -> str:
    body = f'[checks.{check_id}]\nkind = "static"\ncommand = """{command}"""\n'
    if scope is not None:
        body += "scope = [" + ", ".join(f'"{s}"' for s in scope) + "]\n"
    if timeout is not None:
        body += f"timeout = {timeout}\n"
    return body + "\n"


def _level(name: str, checks: list[str], *, trigger: str = "edit", budget: int = 60) -> str:
    listed = ", ".join(f'"{c}"' for c in checks)
    return f'[levels.{name}]\ntrigger = "{trigger}"\nbudget = {budget}\nchecks = [{listed}]\n\n'


def _write(root: Path, body: str) -> None:
    (root / "orchestra.toml").write_text(BASE + body, encoding="utf-8")


def _file(root: Path, name: str) -> Path:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"{name}\n", encoding="utf-8")
    return path


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    Git(root).run("init", "-q")
    return root


def _outcome(run: TriggerRun, check_id: str) -> CheckOutcome:
    matches = [o for o in run.outcomes if o.check_id == check_id]
    assert len(matches) == 1, f"expected one outcome for {check_id}, got {run.outcomes}"
    return matches[0]


def _statuses(run: TriggerRun) -> dict[str, str]:
    return {o.check_id: o.status for o in run.outcomes}


def _timed(root: Path, edited: Path) -> tuple[TriggerRun, float]:
    started = time.monotonic()
    run = run_edit(root, edited)
    return run, time.monotonic() - started


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _assert_dies(pidfile: Path) -> None:
    assert pidfile.exists(), "the check never started its child"
    pid = int(pidfile.read_text(encoding="utf-8"))
    try:
        deadline = time.monotonic() + 3.0
        while _alive(pid) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not _alive(pid), f"child {pid} outlived its check"
    finally:
        if _alive(pid):
            os.kill(pid, signal.SIGKILL)


def _kill_recorded(pidfile: Path) -> None:
    if pidfile.exists():
        pid = int(pidfile.read_text(encoding="utf-8"))
        if _alive(pid):
            os.kill(pid, signal.SIGKILL)


def _spawning_command(pidfile: Path) -> str:
    return f'trap "" TERM; sleep 30 & echo $! > {shlex.quote(str(pidfile))}; wait'


def test_edit_trigger_is_fired() -> None:
    assert "edit" in FIRED_TRIGGERS


def test_files_placeholder_expands_to_only_the_edited_file(repo: Path, tmp_path: Path) -> None:
    seen = tmp_path / "seen"
    _write(
        repo,
        _check("lint", f"printf '%s\\n' {{files}} > {seen}", scope=["src/**"])
        + _level("hook", ["lint"]),
    )
    _file(repo, "src/other.py")
    edited = _file(repo, "src/a.py")
    Git(repo).run("add", "-A")
    run = run_edit(repo, edited)
    assert _statuses(run) == {"lint": "pass"}
    assert seen.read_text(encoding="utf-8").splitlines() == ["src/a.py"]


def test_files_placeholder_expands_for_a_check_without_a_scope(repo: Path, tmp_path: Path) -> None:
    seen = tmp_path / "seen"
    _write(repo, _check("any", f"printf '%s\\n' {{files}} > {seen}") + _level("hook", ["any"]))
    _file(repo, "other.py")
    run = run_edit(repo, _file(repo, "pkg/a.py"))
    assert _statuses(run) == {"any": "pass"}
    assert seen.read_text(encoding="utf-8").splitlines() == ["pkg/a.py"]


def test_edited_file_with_shell_characters_stays_one_argument(repo: Path, tmp_path: Path) -> None:
    seen = tmp_path / "seen"
    _write(repo, _check("any", f"printf '%s\\n' {{files}} > {seen}") + _level("hook", ["any"]))
    run = run_edit(repo, _file(repo, "my file;x.py"))
    assert _statuses(run) == {"any": "pass"}
    assert seen.read_text(encoding="utf-8").splitlines() == ["my file;x.py"]


def test_check_outside_its_scope_is_skipped_and_not_run(repo: Path, tmp_path: Path) -> None:
    web = tmp_path / "web-ran"
    py = tmp_path / "py-ran"
    excluded = tmp_path / "excluded-ran"
    _write(
        repo,
        _check("web", f"touch {web}", scope=["web/**"])
        + _check("py", f"touch {py}", scope=["src/**"])
        + _check("excluded", f"touch {excluded}", scope=["src/**", ":!src/a.py"])
        + _level("hook", ["web", "py", "excluded"]),
    )
    run = run_edit(repo, _file(repo, "src/a.py"))
    assert _statuses(run) == {"web": "skip", "py": "pass", "excluded": "skip"}
    assert py.exists()
    assert not web.exists()
    assert not excluded.exists()


@pytest.mark.parametrize("outside", ["outside.py", "repo-sibling/a.py", "repo/../escape.py"])
def test_path_outside_the_repo_runs_nothing(repo: Path, tmp_path: Path, outside: str) -> None:
    marker = tmp_path / "ran"
    _write(repo, _check("any", f"echo run >> {marker}") + _level("hook", ["any"]))
    inside = run_edit(repo, _file(repo, "a.py"))
    assert _statuses(inside) == {"any": "pass"}
    marker.unlink()
    run = run_edit(repo, _file(tmp_path, outside))
    assert run.outcomes == ()
    assert not marker.exists()


def test_relative_edited_path_resolves_against_the_repo(repo: Path, tmp_path: Path) -> None:
    seen = tmp_path / "seen"
    _write(repo, _check("any", f"printf '%s\\n' {{files}} > {seen}") + _level("hook", ["any"]))
    _file(repo, "pkg/a.py")
    run = run_edit(repo, Path("pkg/a.py"))
    assert _statuses(run) == {"any": "pass"}
    assert seen.read_text(encoding="utf-8").splitlines() == ["pkg/a.py"]
    assert run_edit(repo, Path("../escape.py")).outcomes == ()


def test_only_edit_level_checks_run(repo: Path, tmp_path: Path) -> None:
    other = tmp_path / "commit-ran"
    _write(
        repo,
        _check("fast", "true")
        + _check("slow", f"touch {other}")
        + _level("hook", ["fast"])
        + _level("staged", ["slow"], trigger="commit"),
    )
    run = run_edit(repo, _file(repo, "a.py"))
    assert _statuses(run) == {"fast": "pass"}
    assert not other.exists()


def test_errors_and_crashes_report_fail_and_later_checks_still_run(repo: Path) -> None:
    _write(
        repo,
        _check("error", "exit 3")
        + _check("missing", "definitely-not-a-program-xyz")
        + _check("crash", "kill -9 $$")
        + _check("nocwd", "true").replace(
            'kind = "static"\n', 'kind = "static"\ncwd = "no-such-dir"\n'
        )
        + _check("after", "true")
        + _level("hook", ["error", "missing", "crash", "nocwd", "after"]),
    )
    run = run_edit(repo, _file(repo, "a.py"))
    assert _statuses(run) == {
        "error": "fail",
        "missing": "fail",
        "crash": "fail",
        "nocwd": "fail",
        "after": "pass",
    }
    assert _outcome(run, "error").exit_code == 3


def test_plugin_check_the_edit_runner_cannot_run_reports_fail(repo: Path) -> None:
    _write(repo, '[checks.plug]\nkind = "static"\nplugin = "unit"\n\n' + _level("hook", ["plug"]))
    run = run_edit(repo, _file(repo, "a.py"))
    assert _statuses(run) == {"plug": "fail"}


def test_budget_cancels_a_running_check(repo: Path) -> None:
    _write(repo, _check("slow", "sleep 30") + _level("hook", ["slow"], budget=1))
    run, elapsed = _timed(repo, _file(repo, "a.py"))
    assert _statuses(run) == {"slow": CANCELLED}
    assert elapsed < PROMPT_RETURN_S


def test_budget_caps_a_longer_check_timeout(repo: Path) -> None:
    _write(repo, _check("slow", "sleep 30", timeout=25) + _level("hook", ["slow"], budget=1))
    run, elapsed = _timed(repo, _file(repo, "a.py"))
    assert _statuses(run) == {"slow": CANCELLED}
    assert elapsed < PROMPT_RETURN_S


def test_budget_keeps_a_shorter_check_timeout(repo: Path) -> None:
    _write(
        repo,
        _check("slow", "sleep 30", timeout=1)
        + _check("after", "true")
        + _level("hook", ["slow", "after"], budget=25),
    )
    run, elapsed = _timed(repo, _file(repo, "a.py"))
    assert _statuses(run) == {"slow": "timeout", "after": "pass"}
    assert _outcome(run, "slow").timed_out
    assert elapsed < PROMPT_RETURN_S


def test_budget_expiry_reports_unstarted_checks_as_cancelled(repo: Path, tmp_path: Path) -> None:
    late = tmp_path / "late-ran"
    _write(
        repo,
        _check("first", "true")
        + _check("slow", "sleep 30")
        + _check("late", f"touch {late}")
        + _level("hook", ["first", "slow", "late"], budget=2),
    )
    run, elapsed = _timed(repo, _file(repo, "a.py"))
    assert _statuses(run) == {"first": "pass", "slow": CANCELLED, "late": CANCELLED}
    assert not late.exists()
    assert elapsed < PROMPT_RETURN_S


def test_budget_is_shared_by_the_checks_of_a_level(repo: Path) -> None:
    _write(
        repo,
        _check("one", "sleep 2")
        + _check("two", "sleep 2")
        + _level("hook", ["one", "two"], budget=3),
    )
    run = run_edit(repo, _file(repo, "a.py"))
    assert _statuses(run) == {"one": "pass", "two": CANCELLED}


def test_budget_of_one_level_does_not_cancel_another_level(repo: Path) -> None:
    _write(
        repo,
        _check("slow", "sleep 30")
        + _check("other", "true")
        + _level("tight", ["slow"], budget=1)
        + _level("roomy", ["other"], budget=30),
    )
    run, elapsed = _timed(repo, _file(repo, "a.py"))
    assert _statuses(run) == {"slow": CANCELLED, "other": "pass"}
    assert elapsed < PROMPT_RETURN_S


def test_budget_of_a_shared_check_is_the_smallest_of_its_levels(repo: Path) -> None:
    _write(
        repo,
        _check("slow", "sleep 30")
        + _level("roomy", ["slow"], budget=30)
        + _level("tight", ["slow"], budget=1),
    )
    run, elapsed = _timed(repo, _file(repo, "a.py"))
    assert _statuses(run) == {"slow": CANCELLED}
    assert elapsed < PROMPT_RETURN_S
    assert {t.name: t.over_budget for t in run.levels} == {"roomy": False, "tight": True}


def test_budget_timings_report_each_edit_level(repo: Path) -> None:
    _write(
        repo,
        _check("slow", "sleep 30")
        + _check("quick", "true")
        + _level("tight", ["slow"], budget=1)
        + _level("roomy", ["quick"], budget=30)
        + _level("staged", ["quick"], trigger="commit"),
    )
    run = run_edit(repo, _file(repo, "a.py"))
    assert [(t.name, t.budget_s, t.over_budget) for t in run.levels] == [
        ("tight", 1, True),
        ("roomy", 30, False),
    ]
    durations = {t.name: t.duration_s for t in run.levels}
    assert durations["tight"] == _outcome(run, "slow").duration_s
    assert durations["roomy"] == _outcome(run, "quick").duration_s


def test_budget_cancelled_check_that_exits_zero_on_term_is_not_a_pass(repo: Path) -> None:
    _write(
        repo,
        _check("sly", 'trap "exit 0" TERM; sleep 30 & wait') + _level("hook", ["sly"], budget=1),
    )
    run, elapsed = _timed(repo, _file(repo, "a.py"))
    assert _statuses(run) == {"sly": CANCELLED}
    assert elapsed < PROMPT_RETURN_S


def test_budget_expiry_kills_the_whole_process_group(repo: Path, tmp_path: Path) -> None:
    pidfile = tmp_path / "child.pid"
    _write(repo, _check("tree", _spawning_command(pidfile)) + _level("hook", ["tree"], budget=1))
    run, elapsed = _timed(repo, _file(repo, "a.py"))
    assert _statuses(run) == {"tree": CANCELLED}
    _assert_dies(pidfile)
    assert elapsed < PROMPT_RETURN_S


def test_budget_check_timeout_kills_the_whole_process_group(repo: Path, tmp_path: Path) -> None:
    pidfile = tmp_path / "child.pid"
    _write(
        repo,
        _check("tree", _spawning_command(pidfile), timeout=1) + _level("hook", ["tree"], budget=25),
    )
    run, elapsed = _timed(repo, _file(repo, "a.py"))
    assert _statuses(run) == {"tree": "timeout"}
    _assert_dies(pidfile)
    assert elapsed < PROMPT_RETURN_S


def test_edit_run_with_a_store_opens_it_never_and_writes_no_records(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    root = tmp_path / "repo"
    project = make_project(root)
    _write(
        root,
        _check("ok", "true")
        + _check("bad", "false")
        + _check("slow", "sleep 30")
        + _level("hook", ["ok", "bad", "slow"], budget=2),
    )
    edited = _file(root, "a.py")
    records = project.records()
    token = project.change_token()
    opened: list[object] = []

    def refuse(*args: object, **_kwargs: object) -> None:
        opened.append(args)
        raise AssertionError("edit run opened a store")

    with monkeypatch.context() as patched:
        patched.setattr(Project, "__init__", refuse)
        run = run_edit(root, edited)
    assert _statuses(run) == {"ok": "pass", "bad": "fail", "slow": CANCELLED}
    assert opened == []
    assert project.records() == records
    assert project.change_token() == token


def _tree(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def test_edit_run_without_a_store_succeeds_with_no_records_or_files(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CANON_STORE", raising=False)
    _write(repo, _check("ok", "true") + _level("hook", ["ok"]))
    edited = _file(repo, "a.py")
    before = _tree(tmp_path)
    run = run_edit(repo, edited)
    assert _statuses(run) == {"ok": "pass"}
    assert _tree(tmp_path) == before


def _traced(root: Path, edited: Path) -> tuple[TriggerRun, int]:
    tracemalloc.start()
    try:
        run = run_edit(root, edited)
        return run, tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_output_tail_combines_stdout_and_stderr(repo: Path) -> None:
    _write(
        repo,
        _check("bad", "echo to-stdout; echo to-stderr >&2; exit 1") + _level("hook", ["bad"]),
    )
    outcome = _outcome(run_edit(repo, _file(repo, "a.py")), "bad")
    assert outcome.status == "fail"
    assert outcome.output_tail == "to-stdout\nto-stderr\n"


def test_output_tail_belongs_to_its_own_check(repo: Path) -> None:
    _write(
        repo,
        _check("one", "echo first; exit 1")
        + _check("two", "echo second; exit 1")
        + _level("hook", ["one", "two"]),
    )
    run = run_edit(repo, _file(repo, "a.py"))
    assert {o.check_id: o.output_tail for o in run.outcomes} == {
        "one": "first\n",
        "two": "second\n",
    }


def test_output_tail_of_huge_output_keeps_the_end_in_bounded_memory(repo: Path) -> None:
    _write(
        repo,
        _check("loud", "head -c 50000000 /dev/zero | tr '\\\\0' x; echo THE-END; exit 1")
        + _level("hook", ["loud"]),
    )
    run, peak = _traced(repo, _file(repo, "a.py"))
    outcome = _outcome(run, "loud")
    assert outcome.status == "fail"
    assert outcome.output_tail.endswith("xxxTHE-END\n")
    assert len(outcome.output_tail) == OUTPUT_TAIL_LIMIT
    assert peak < PEAK_MEMORY_BYTES


def test_output_tail_tolerates_bytes_that_are_not_utf8(repo: Path) -> None:
    _write(
        repo,
        _check("binary", "printf '\\\\377\\\\376 readable'; exit 1") + _level("hook", ["binary"]),
    )
    outcome = _outcome(run_edit(repo, _file(repo, "a.py")), "binary")
    assert outcome.status == "fail"
    assert outcome.output_tail == "\ufffd\ufffd readable"


def test_output_tail_keeps_partial_output_when_the_budget_cancels(repo: Path) -> None:
    _write(
        repo,
        _check("slow", "echo partial; echo warned >&2; sleep 30")
        + _level("hook", ["slow"], budget=1),
    )
    outcome = _outcome(run_edit(repo, _file(repo, "a.py")), "slow")
    assert outcome.status == CANCELLED
    assert outcome.output_tail == "partial\nwarned\n"


def test_output_tail_keeps_partial_output_when_the_check_budget_times_out(repo: Path) -> None:
    _write(
        repo,
        _check("slow", "echo partial; sleep 30", timeout=1) + _level("hook", ["slow"], budget=25),
    )
    outcome = _outcome(run_edit(repo, _file(repo, "a.py")), "slow")
    assert outcome.status == "timeout"
    assert outcome.output_tail == "partial\n"


def test_output_tail_of_endless_output_stays_within_budget_and_memory(repo: Path) -> None:
    _write(repo, _check("endless", "yes") + _level("hook", ["endless"], budget=1))
    run, peak = _traced(repo, _file(repo, "a.py"))
    outcome = _outcome(run, "endless")
    assert outcome.status == CANCELLED
    assert len(outcome.output_tail) == OUTPUT_TAIL_LIMIT
    assert peak < PEAK_MEMORY_BYTES


def test_output_tail_does_not_wait_for_a_child_that_holds_the_pipe(
    repo: Path, tmp_path: Path
) -> None:
    pidfile = tmp_path / "child.pid"
    _write(
        repo,
        _check("leaves", f"echo done; sleep 30 & echo $! > {pidfile}; exit 1")
        + _level("hook", ["leaves"]),
    )
    try:
        run, elapsed = _timed(repo, _file(repo, "a.py"))
        outcome = _outcome(run, "leaves")
        assert outcome.status == "fail"
        assert outcome.output_tail == "done\n"
        assert elapsed < PROMPT_RETURN_S
    finally:
        _kill_recorded(pidfile)


def test_output_tail_does_not_wait_for_a_child_that_keeps_writing(
    repo: Path, tmp_path: Path
) -> None:
    pidfile = tmp_path / "child.pid"
    _write(
        repo,
        _check("leaves", f"yes & echo $! > {pidfile}; exit 1") + _level("hook", ["leaves"]),
    )
    try:
        run, elapsed = _timed(repo, _file(repo, "a.py"))
        outcome = _outcome(run, "leaves")
        assert outcome.status == "fail"
        assert len(outcome.output_tail) <= OUTPUT_TAIL_LIMIT
        assert elapsed < PROMPT_RETURN_S
        _assert_dies(pidfile)
    finally:
        _kill_recorded(pidfile)


def test_output_tail_check_that_closes_its_output_is_still_cancelled_by_the_budget(
    repo: Path,
) -> None:
    _write(
        repo,
        _check("quiet", "echo before; exec >/dev/null 2>&1; sleep 30")
        + _level("hook", ["quiet"], budget=1),
    )
    run, elapsed = _timed(repo, _file(repo, "a.py"))
    outcome = _outcome(run, "quiet")
    assert outcome.status == CANCELLED
    assert outcome.output_tail == "before\n"
    assert elapsed < PROMPT_RETURN_S


def test_output_tail_is_absent_from_the_json_of_a_run(repo: Path) -> None:
    _write(
        repo,
        _check("loud", "echo noise; exit 1") + _level("staged", ["loud"], trigger="commit"),
    )
    run = run_trigger(repo, "commit", "r", changed_paths=["a.py"], base=None)
    outcome = _outcome(run, "loud")
    assert outcome.output_tail == "noise\n"
    assert set(outcome_to_json(outcome)) == {
        "check_id",
        "status",
        "gate",
        "levels",
        "exit_code",
        "duration_s",
        "timed_out",
        "reason",
    }


def test_outcome_json_includes_cache_fields_when_they_are_set() -> None:
    outcome = CheckOutcome(
        "slow",
        "pass",
        "block",
        ("task",),
        0,
        1.0,
        execution_digest="abc",
        scope_digest="def",
        reused_from="rec-1",
    )
    assert outcome_to_json(outcome)["execution_digest"] == "abc"
    assert outcome_to_json(outcome)["scope_digest"] == "def"
    assert outcome_to_json(outcome)["reused_from"] == "rec-1"
