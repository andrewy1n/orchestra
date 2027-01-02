from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from canon_support import make_project
from check_runner_support import register_test_runner
from test_impacted_task_close import _CONFIG, EFFORT, PHASE, _task

from orchestra.canon.check_run import CHECK_RUN_TYPE, read_check_run
from orchestra.canon.workspace import data_dir
from orchestra.conductor.tasks.task_checks import run_task_checks
from orchestra.conductor.verification.levels import budget, run_trigger
from orchestra.config.project_config import ProjectConfigError
from orchestra.score.planning.work_item import read_work_item
from orchestra.tools import Git
from orchestra.tuner.selection.coverage_map import MAP_FILENAME
from orchestra.tuner.selection.durations import TIMES_FILENAME

REPO_ROOT = Path(__file__).resolve().parents[2]
_PYTEST = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]


def _config(
    *,
    extra: str = "",
    check_extra: str = "",
    time_limit: int = 60,
    test_source: str = "def test_app():\n    assert True\n",
) -> str:
    runner = [*_PYTEST, "{tests}", "--junitxml={report}"]
    lines = [
        "[verify.unit]",
        f"runner = {json.dumps(runner)}",
        "",
        "[verify.test-impacted]",
        'base = "main"',
        'source_roots = ["src"]',
        'full_suite = ["full"]',
        "max_map_age_days = 14",
        'batches = [["tests"]]',
        "",
        "[checks.full]",
        'kind = "dynamic"',
        'command = "true"',
        "",
        "[checks.test-impacted]",
        'kind = "dynamic"',
        'plugin = "test-impacted"',
        f"timeout = {time_limit}",
        check_extra,
        "",
        "[levels.task]",
        'trigger = "task-close"',
        "budget = 60",
        'checks = ["test-impacted"]',
        "",
        extra,
    ]
    return "\n".join(lines) + "\n"


def _repo(
    tmp_path: Path,
    config: str,
    *,
    test_source: str = "def test_app():\n    assert True\n",
    times: dict[str, float] | None = None,
) -> tuple[Path, str, Path]:
    project = make_project(tmp_path)
    root = tmp_path
    git = Git(root)
    (root / "src").mkdir(exist_ok=True)
    (root / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
    (root / "tests").mkdir(exist_ok=True)
    (root / "tests" / "test_app.py").write_text(test_source, encoding="utf-8")
    (root / "orchestra.toml").write_text(config, encoding="utf-8")
    git.text("add", "-A")
    git.text("commit", "-qm", "base")
    git.text("branch", "-M", "main")
    main = git.text("rev-parse", "HEAD")
    map_path = data_dir(project) / MAP_FILENAME
    map_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "commit": main,
                "entries": {"src/app.py": ["tests/test_app.py"]},
            }
        ),
        encoding="utf-8",
    )
    if times is not None:
        map_path.with_name(TIMES_FILENAME).write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "local": times,
                    "ci": {},
                    "speed_samples": [],
                }
            ),
            encoding="utf-8",
        )
    git.text("switch", "-qc", "work")
    (root / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    git.text("add", "-A")
    git.text("commit", "-qm", "change")
    return root, git.text("rev-parse", "HEAD"), map_path


def _wait_until(predicate, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.02)
    pytest.fail("timed out waiting for condition")


def _hold_slot(tmp_path: Path, lane: Path) -> tuple[subprocess.Popen[str], Path]:
    ready = tmp_path / "holder-ready"
    release = tmp_path / "holder-release"
    script = """
import sys, time
from pathlib import Path
from orchestra.conductor.verification.levels import budget
ready, release = Path(sys.argv[1]), Path(sys.argv[2])
with budget.verification_slot("holder"):
    ready.write_text("1")
    while not release.exists():
        time.sleep(0.01)
"""
    env = dict(os.environ)
    env[budget.LOCK_DIR] = str(lane)
    env.pop(budget.OWNER, None)
    process = subprocess.Popen(
        [sys.executable, "-c", script, str(ready), str(release)],
        cwd=REPO_ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_until(ready.is_file)
    except BaseException:
        process.kill()
        process.wait()
        raise
    return process, release


def _release(process: subprocess.Popen[str], release: Path) -> None:
    release.touch()
    process.wait(timeout=10)
    out, err = process.communicate(timeout=1)
    assert process.returncode == 0, f"{out}\n{err}"


@pytest.fixture
def lane(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "lane"
    monkeypatch.setenv(budget.LOCK_DIR, str(directory))
    monkeypatch.delenv(budget.OWNER, raising=False)
    return directory


def _runner_tables(entries: dict[str, dict[str, object]], routing: str) -> str:
    lines: list[str] = []
    for name, config in entries.items():
        lines.extend(
            [
                f"[verification.runners.{name}]",
                'adapter = "test"',
                f"[verification.runners.{name}.config]",
            ]
        )
        for key, value in config.items():
            rendered = json.dumps(value) if not isinstance(value, bool) else str(value).lower()
            if isinstance(value, str):
                rendered = json.dumps(value)
            lines.append(f"{key} = {rendered}")
        lines.append("")
    lines.append("[verification.routing]")
    lines.append(routing)
    return "\n".join(lines) + "\n"


def test_short_check_uses_local_with_a_free_slot_and_remote_behind_a_holder(
    tmp_path: Path, lane: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    register_test_runner(monkeypatch)
    tables = _runner_tables(
        {"remote": {"remote": True, "queue_s": 0.0, "run_s": 5.0}},
        'pool = ["local", "remote"]\npolicy = "fastest"',
    )
    root, head, _map_path = _repo(tmp_path, _config(extra=tables), times={"tests/test_app.py": 0.4})

    free = run_trigger(root, "task-close", head, base="main")
    (free_outcome,) = free.outcomes
    assert free_outcome.status == "pass"
    assert free_outcome.runner == "local"

    holder, release = _hold_slot(tmp_path, lane)
    try:
        held = run_trigger(root, "task-close", head, base="main")
        (held_outcome,) = held.outcomes
        assert held_outcome.status == "pass"
        assert held_outcome.runner == "remote"
        assert holder.poll() is None
    finally:
        _release(holder, release)


@pytest.mark.parametrize(
    ("limit", "expected"),
    [("5s", "remote-a"), ("1s", "local-runner")],
)
def test_preference_limit_picks_the_earliest_remote_inside_it(
    tmp_path: Path,
    lane: Path,
    monkeypatch: pytest.MonkeyPatch,
    limit: str,
    expected: str,
) -> None:
    del lane
    register_test_runner(monkeypatch)
    tables = _runner_tables(
        {
            "local-runner": {"queue_s": 0.0, "run_s": 10.0},
            "remote-a": {"remote": True, "queue_s": 0.0, "run_s": 12.0},
            "remote-b": {"remote": True, "queue_s": 0.0, "run_s": 14.0},
        },
        'pool = ["local-runner", "remote-a", "remote-b"]\npolicy = "fastest"\n'
        f'prefer_remote_within = "{limit}"',
    )
    root, head, _map_path = _repo(tmp_path, _config(extra=tables))

    (outcome,) = run_trigger(root, "task-close", head, base="main").outcomes

    assert outcome.status == "pass"
    assert outcome.runner == expected


def test_fastest_tie_keeps_pool_order(
    tmp_path: Path, lane: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del lane
    register_test_runner(monkeypatch)
    tables = _runner_tables(
        {
            "a": {"remote": True, "queue_s": 1.0, "run_s": 4.0},
            "b": {"remote": True, "queue_s": 0.0, "run_s": 5.0},
        },
        'pool = ["a", "b"]\npolicy = "fastest"',
    )
    root, head, _map_path = _repo(tmp_path, _config(extra=tables))

    (outcome,) = run_trigger(root, "task-close", head, base="main").outcomes

    assert outcome.status == "pass"
    assert outcome.runner == "a"


def test_preference_skips_a_runner_without_an_estimate_and_records_the_reason(
    tmp_path: Path, lane: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del lane
    register_test_runner(monkeypatch)
    tables = _runner_tables(
        {
            "no-estimate": {"remote": True, "reason": "no times for this runner"},
            "first": {"remote": True, "queue_s": 0.0, "run_s": 8.0},
            "second": {"remote": True, "queue_s": 0.0, "run_s": 1.0},
        },
        'pool = ["no-estimate", "first", "second"]\npolicy = "preference"',
    )
    root, head, _map_path = _repo(tmp_path, _config(extra=tables))

    (outcome,) = run_trigger(root, "task-close", head, base="main").outcomes

    assert outcome.status == "pass"
    assert outcome.runner == "first"
    output = json.loads(outcome.output_tail)
    routing = {entry["runner"]: entry for entry in output["routing"]}
    assert routing["no-estimate"] == {
        "runner": "no-estimate",
        "reason": "no times for this runner",
    }
    assert routing["first"]["predicted_run_s"] == 8.0


@pytest.mark.parametrize("operation", ["estimate", "start", "poll", "collect"])
def test_a_runner_fault_moves_the_check_to_the_next_runner(
    tmp_path: Path, lane: Path, monkeypatch: pytest.MonkeyPatch, operation: str
) -> None:
    del lane
    register_test_runner(monkeypatch)
    tables = _runner_tables(
        {
            "bad": {
                "remote": True,
                "queue_s": 0.0,
                "run_s": 1.0,
                "fault": operation,
                "fault_message": f"{operation} broke",
            },
            "good": {
                "remote": True,
                "queue_s": 1.0,
                "run_s": 2.0,
                "address": "https://example.test/runs/7",
            },
        },
        'pool = ["bad", "good"]\npolicy = "preference"',
    )
    root, head, _map_path = _repo(tmp_path, _config(extra=tables))

    (outcome,) = run_trigger(root, "task-close", head, base="main").outcomes

    assert outcome.status == "pass"
    assert outcome.runner == "good"
    output = json.loads(outcome.output_tail)
    routing = {entry["runner"]: entry for entry in output["routing"]}
    assert f"{operation} broke" in routing["bad"]["fault"]
    assert routing["good"]["predicted_queue_s"] == 1.0
    assert routing["good"]["predicted_run_s"] == 2.0
    assert routing["good"]["address"] == "https://example.test/runs/7"


def test_a_runner_report_pins_later_attempts_after_refresh(
    tmp_path: Path, lane: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del lane
    register_test_runner(monkeypatch)
    first_trace = tmp_path / "first-trace"
    second_trace = tmp_path / "second-trace"
    tables = _runner_tables(
        {
            "first": {
                "remote": True,
                "queue_s": 0.0,
                "run_s": 5.0,
                "trace": str(first_trace),
            },
            "second": {
                "remote": True,
                "queue_s": 0.0,
                "run_s": 0.1,
                "trace": str(second_trace),
            },
        },
        'pool = ["first", "second"]\npolicy = "preference"',
    )
    refresh = json.dumps("printf 'def test_app():\\n    assert True\\n' > tests/test_app.py")
    config = _config(
        extra=tables,
        check_extra=f"refresh = {refresh}",
        test_source="def test_app():\n    assert False\n",
    )
    root, head, _map_path = _repo(
        tmp_path, config, test_source="def test_app():\n    assert False\n"
    )

    (outcome,) = run_trigger(root, "task-close", head, base="main").outcomes

    assert outcome.status == "pass"
    assert outcome.refreshed is True
    assert outcome.runner == "first"
    assert first_trace.read_text().splitlines().count("estimate") == 2
    assert first_trace.read_text().splitlines().count("start") == 2
    assert second_trace.read_text().splitlines().count("estimate") == 1
    assert "start" not in second_trace.read_text().splitlines()
    output = json.loads(outcome.output_tail)
    assert [entry["runner"] for entry in output["routing"]] == ["first"]


def test_timeout_is_final_and_does_not_try_the_next_runner(
    tmp_path: Path, lane: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del lane
    register_test_runner(monkeypatch)
    tables = _runner_tables(
        {
            "first": {"remote": True, "queue_s": 0.0, "run_s": 1.0},
            "second": {
                "remote": True,
                "queue_s": 0.0,
                "run_s": 1.0,
                "fault": "start",
                "fault_message": "second must not run",
            },
        },
        'pool = ["first", "second"]\npolicy = "preference"',
    )
    config = _config(
        extra=tables,
        time_limit=1,
        test_source=("import time\n\ndef test_app():\n    time.sleep(10)\n"),
    )
    root, head, _map_path = _repo(
        tmp_path,
        config,
        test_source="import time\n\ndef test_app():\n    time.sleep(10)\n",
    )

    (outcome,) = run_trigger(root, "task-close", head, base="main").outcomes

    assert outcome.status == "timeout"
    assert outcome.timed_out is True
    assert outcome.runner == "first"
    assert outcome.reason.startswith("plugin test-impacted exceeded")


def test_timeout_is_final_and_skips_retries_and_refresh(
    tmp_path: Path, lane: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del lane
    register_test_runner(monkeypatch)
    first_trace = tmp_path / "first-trace"
    second_trace = tmp_path / "second-trace"
    tables = _runner_tables(
        {
            "first": {
                "remote": True,
                "queue_s": 0.0,
                "run_s": 1.0,
                "trace": str(first_trace),
            },
            "second": {
                "remote": True,
                "queue_s": 0.0,
                "run_s": 1.0,
                "trace": str(second_trace),
            },
        },
        'pool = ["first", "second"]\npolicy = "preference"',
    )
    marker = tmp_path / "refreshed"
    refresh = json.dumps(f"touch {marker}")
    source = "import time\n\ndef test_app():\n    time.sleep(10)\n"
    config = _config(
        extra=tables,
        check_extra=f"retries = 1\nrefresh = {refresh}",
        time_limit=1,
        test_source=source,
    )
    root, head, _map_path = _repo(tmp_path, config, test_source=source)

    (outcome,) = run_trigger(root, "task-close", head, base="main").outcomes

    assert outcome.status == "timeout"
    assert outcome.timed_out is True
    assert outcome.refreshed is False
    assert not marker.exists()
    assert first_trace.read_text().splitlines() == ["estimate", "start"]
    assert second_trace.read_text().splitlines() == ["estimate"]


def test_all_runners_share_the_check_time_limit(
    tmp_path: Path, lane: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del lane
    register_test_runner(monkeypatch)
    second_trace = tmp_path / "second-trace"
    tables = _runner_tables(
        {
            "first": {
                "remote": True,
                "queue_s": 0.0,
                "run_s": 1.0,
                "delay_s": 1.2,
                "fault": "start",
                "fault_message": "slow start failed",
            },
            "second": {
                "remote": True,
                "queue_s": 0.0,
                "run_s": 1.0,
                "trace": str(second_trace),
            },
        },
        'pool = ["first", "second"]\npolicy = "preference"',
    )
    source = "import time\n\ndef test_app():\n    time.sleep(1.4)\n"
    config = _config(extra=tables, time_limit=2, test_source=source)
    root, head, _map_path = _repo(tmp_path, config, test_source=source)

    (outcome,) = run_trigger(root, "task-close", head, base="main").outcomes

    assert "start" in second_trace.read_text().splitlines()
    assert outcome.status == "timeout"
    assert outcome.timed_out is True


def test_every_faulting_runner_fails_and_names_each_cause(
    tmp_path: Path, lane: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del lane
    register_test_runner(monkeypatch)
    tables = _runner_tables(
        {
            "first": {
                "remote": True,
                "fault": "estimate",
                "fault_message": "first estimate broke",
            },
            "second": {
                "remote": True,
                "fault": "start",
                "fault_message": "second start broke",
            },
        },
        'pool = ["first", "second"]\npolicy = "preference"',
    )
    root, head, _map_path = _repo(tmp_path, _config(extra=tables))

    (outcome,) = run_trigger(root, "task-close", head, base="main").outcomes

    assert outcome.status == "fail"
    assert "runner first failed" in outcome.reason
    assert "first estimate broke" in outcome.reason
    assert "runner second failed" in outcome.reason
    assert "second start broke" in outcome.reason


def test_admission_error_fails_without_trying_the_next_runner(
    tmp_path: Path, lane: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    del lane
    register_test_runner(monkeypatch)
    second_trace = tmp_path / "second-trace"
    tables = _runner_tables(
        {
            "first": {"queue_s": 0.0, "run_s": 1.0},
            "second": {
                "remote": True,
                "queue_s": 0.0,
                "run_s": 1.0,
                "trace": str(second_trace),
            },
        },
        'pool = ["first", "second"]\npolicy = "preference"',
    )
    root, head, _map_path = _repo(tmp_path, _config(extra=tables))

    def broken_slot(*args: object, **kwargs: object) -> object:
        del args, kwargs
        raise RuntimeError("slot broken")

    monkeypatch.setattr(budget, "verification_slot", broken_slot)

    (outcome,) = run_trigger(root, "task-close", head, base="main").outcomes

    assert outcome.status == "fail"
    assert "verification admission failed: slot broken" in outcome.reason
    assert "start" not in second_trace.read_text().splitlines()


def test_stored_check_run_has_routing_after_a_fault_and_a_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    register_test_runner(monkeypatch)
    extra = """
[verification.runners.remote]
adapter = "test"
[verification.runners.remote.config]
remote = true
queue_s = 0.5
run_s = 2.0
fault = "start"
fault_message = "remote start broke"
address = "https://example.test/runs/1"

[verification.runners.backup]
adapter = "test"
[verification.runners.backup.config]
remote = true
queue_s = 1.0
run_s = 3.5
address = "https://example.test/runs/2"

[verification.routing]
pool = ["remote", "backup"]
policy = "preference"
"""
    project, tree, revision = _task(tmp_path, _CONFIG + extra)

    reasons = run_task_checks(
        project,
        tree,
        phase=PHASE,
        effort=EFFORT,
        base=f"phase/{PHASE}",
        revision=revision,
        work_item=read_work_item(project.resolve("score:work-item", "a")),
    )

    assert reasons == ()
    (record,) = project.list(CHECK_RUN_TYPE)
    run = read_check_run(record)
    assert run.check_name == "test-impacted"
    assert run.runner == "backup"
    assert run.predicted_queue_s == 1.0
    assert run.predicted_run_s == 3.5
    assert run.queue_s == 0.0
    assert run.run_s is not None and run.run_s > 0.0
    body_text = record.get("body")
    assert isinstance(body_text, str)
    body = json.loads(body_text)
    assert [entry["runner"] for entry in body["routing"]] == ["remote", "backup"]
    first, second = body["routing"]
    assert first["predicted_queue_s"] == 0.5
    assert first["predicted_run_s"] == 2.0
    assert "remote start broke" in first["fault"]
    assert "address" not in first
    assert second["predicted_queue_s"] == 1.0
    assert second["predicted_run_s"] == 3.5
    assert second["address"] == "https://example.test/runs/2"
    assert "fault" not in second


def test_invalid_pool_and_preference_refuse_the_run_before_a_test_starts(
    tmp_path: Path, lane: Path
) -> None:
    del lane
    for extra, message in (
        (
            '[verification.routing]\npool = ["local", "local"]\n',
            r"verification\.routing\.pool names a runner more than once",
        ),
        (
            '[verification.routing]\npolicy = "preference"\nprefer_remote_within = "5m"\n',
            r"verification\.routing\.prefer_remote_within is valid only with the policy fastest",
        ),
    ):
        root, head, _map_path = _repo(
            tmp_path / str(len(message)),
            _config(extra=extra),
            test_source='from pathlib import Path\n\ndef test_app():\n    Path("ran").touch()\n',
        )
        with pytest.raises(ProjectConfigError, match=message):
            run_trigger(root, "task-close", head, base="main")
        assert not (root / "ran").exists()
