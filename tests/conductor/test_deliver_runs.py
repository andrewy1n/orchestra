from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from deliver_runs_support import CANCELLED, blocked, crashed, finished, write_run

from orchestra.canon.types import JsonObject
from orchestra.conductor.agents.runs import (
    deliver_runs,
    phase_runs,
    runs_fingerprint,
    stopped_runs,
)
from orchestra.conductor.agents.telemetry import (
    DeliverEvent,
    TelemetryError,
    append_event,
    phase_deliver_dir,
)
from orchestra.tools.git import Git

PHASE = "p1"
START = datetime(2026, 12, 20, 9, tzinfo=UTC)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git = Git(root)
    git.run("init", "-q")
    git.run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init", "--allow-empty")
    return root


def _blocked_event(repo: Path, at: datetime, reason: str) -> None:
    append_event(
        repo,
        PHASE,
        DeliverEvent(
            at=at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            group="verify",
            scope=PHASE,
            kind="BLOCKED",
            summary="blocked",
            fields={"reason": reason},
        ),
    )


@pytest.mark.parametrize(
    ("result", "outcome", "cause", "detail"),
    [
        pytest.param(finished(), "ready", "", "", id="ready"),
        pytest.param(finished("merged"), "merged", "", "", id="merged"),
        pytest.param(CANCELLED, "cancelled", "", "", id="cancelled"),
        pytest.param(
            crashed(PHASE, "cannot open the store: database is locked"),
            "stopped",
            "store-locked",
            "cannot open the store: database is locked",
            id="store-locked",
        ),
        pytest.param(
            crashed(PHASE, "SQLite transaction failed: wal_insert_begin failed"),
            "stopped",
            "store-locked",
            "SQLite transaction failed: wal_insert_begin failed",
            id="store-write-locked",
        ),
        pytest.param(
            crashed(PHASE, "phase 'p1' depends on phase 'p0' from another effort"),
            "stopped",
            "dependency",
            "phase 'p1' depends on phase 'p0' from another effort",
            id="dependency",
        ),
        pytest.param(
            {**crashed(PHASE, "database is locked"), "error_kind": "dependency"},
            "stopped",
            "dependency",
            "database is locked",
            id="recorded-kind-overrides-text",
        ),
        pytest.param(crashed(PHASE, "boom"), "stopped", "crashed", "boom", id="crashed"),
        pytest.param(blocked("no reason"), "stopped", "untyped", "no reason", id="untyped"),
        pytest.param(
            None,
            "no-result",
            "no-result",
            "The worker ended and wrote no result.",
            id="no-result",
        ),
    ],
)
def test_the_result_file_decides_how_a_run_ended(
    repo: Path, result: JsonObject | None, outcome: str, cause: str, detail: str
) -> None:
    write_run(repo, PHASE, "r1", START, minutes=12, result=result)

    [run] = phase_runs(repo, PHASE)

    assert (run.outcome, run.cause, run.detail) == (outcome, cause, detail)
    assert (run.started_at, run.ended_at) == (START, START + timedelta(minutes=12))


def test_a_blocked_run_takes_the_reason_of_its_own_event(repo: Path) -> None:
    write_run(repo, PHASE, "r2", START + timedelta(hours=1), result=blocked("max rounds"))
    write_run(repo, PHASE, "r1", START, result=blocked("no compiler"))
    _blocked_event(repo, START + timedelta(minutes=9), "environment")
    _blocked_event(repo, START + timedelta(minutes=69), "repair-stalled")

    assert [(run.run_id, run.cause) for run in phase_runs(repo, PHASE)] == [
        ("r1", "environment"),
        ("r2", "repair-stalled"),
    ]


def test_only_the_latest_run_with_a_live_worker_is_running(repo: Path) -> None:
    write_run(repo, PHASE, "r1", START, worker_pid=os.getpid())
    write_run(repo, PHASE, "r2", START + timedelta(hours=1), worker_pid=os.getpid())

    old, latest = phase_runs(repo, PHASE)

    assert old.outcome == "no-result"
    assert (latest.outcome, latest.ended_at) == ("running", None)


def test_the_fingerprint_changes_when_a_worker_dies_without_a_result(repo: Path) -> None:
    directory = write_run(repo, PHASE, "r1", START, worker_pid=os.getpid())
    alive = runs_fingerprint(repo)

    ready = directory / "ready.json"
    ready.write_text(ready.read_text().replace(str(os.getpid()), str(2**22 + 1)))

    assert runs_fingerprint(repo) != alive


def test_a_run_that_never_became_ready_is_left_out(repo: Path) -> None:
    (phase_deliver_dir(repo, PHASE) / "runs" / "r1").mkdir(parents=True)

    assert deliver_runs(repo) == {}


def test_a_phase_is_stopped_until_a_run_finishes_or_a_person_cancels_it(repo: Path) -> None:
    results = {
        "stopped-twice": (finished(), blocked("a"), None),
        "finished": (blocked("a"), finished()),
        "cancelled": (blocked("a"), CANCELLED),
    }
    for phase, history in results.items():
        for index, result in enumerate(history):
            write_run(repo, phase, f"r{index}", START + timedelta(hours=index), result=result)

    found = stopped_runs(deliver_runs(repo))

    assert {phase: (item.run.run_id, item.in_a_row) for phase, item in found.items()} == {
        "stopped-twice": ("r2", 2)
    }


def test_a_directory_outside_git_has_no_runs(tmp_path: Path) -> None:
    assert deliver_runs(tmp_path) == {}
    assert phase_runs(tmp_path, PHASE) == ()


def test_a_corrupt_result_names_its_file(repo: Path) -> None:
    directory = write_run(repo, PHASE, "r1", START, result=finished())
    (directory / "result.json").write_text("{", encoding="utf-8")

    with pytest.raises(TelemetryError, match=r"r1/result\.json"):
        deliver_runs(repo)
