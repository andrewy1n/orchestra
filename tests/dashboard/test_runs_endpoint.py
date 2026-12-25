from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from canon_support import create, make_project
from deliver_runs_support import CANCELLED, blocked, finished, write_run
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from orchestra.canon.project import Project
from orchestra.canon.types import JsonValue
from orchestra.conductor.agents.telemetry import (
    DeliverEvent,
    JobEndEntry,
    JobStartEntry,
    RunState,
    append_event,
    append_job,
    write_run_state,
)
from orchestra.conductor.agents.types import ErrorKind
from orchestra.tools.github import GitHubPullRequest

EFFORT = "alpha"
PHASE = "p1"
PHASE_BODY = "## Problem\n\nP\n\n## Approach\n\nA\n\n## Exit criteria\n\nE\n\n## Landing\n"
NOW = datetime.now(timezone.utc).replace(microsecond=0)


@pytest.fixture
def project(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "repo")
    create(project, "score:effort", EFFORT, {"goal": "Ship", "kind": "deliver"})
    record = create(
        project,
        "score:phase",
        PHASE,
        {"title": "Phase one", "ordinal": 1, "effort": EFFORT},
        PHASE_BODY,
    )
    project.update(record["id"], transition="in_progress")
    return project


@pytest.fixture
def client(project: Project) -> TestClient:
    return TestClient(create_app(project))


def _start_entry(job_id: str, at: datetime) -> JobStartEntry:
    return JobStartEntry(job_id=job_id, at=at.isoformat(), role="build", name="t1", runner="sol")


def _end_entry(
    job_id: str, at: datetime, *, tokens: int | None = None, error_kind: ErrorKind = "none"
) -> JobEndEntry:
    return JobEndEntry(
        role="build",
        name="t1",
        runner="sol",
        status="ok" if error_kind == "none" else "error",
        error_kind=error_kind,
        duration_s=120.0,
        pool=("sol",),
        policy="round-robin",
        dropped=(),
        tier_moves=(),
        job_id=job_id,
        at=at.isoformat(),
        tokens_total=tokens,
    )


def _merge_event(at: datetime, *tasks: str) -> DeliverEvent:
    names: list[JsonValue] = [*tasks]
    return DeliverEvent(
        at=at.isoformat(),
        group="build",
        scope=PHASE,
        kind="MERGE",
        summary="merged",
        fields={"merged": names},
    )


def _live_run(root: Path, started: datetime, stage: str) -> None:
    write_run(root, PHASE, "live", started, worker_pid=os.getpid())
    write_run_state(
        root,
        RunState(
            pid=os.getpid(),
            phase=PHASE,
            status="running",
            stage=stage,
            started_at=started.isoformat(),
            updated_at=started.isoformat(),
        ),
    )


def test_a_store_with_no_deliver_logs_has_no_runs(client: TestClient) -> None:
    body = client.get("/api/runs").json()

    assert (body["older"], body["phases"], body["runs"]) == (0, [], [])


def test_runs_come_newest_first_with_the_work_done_in_each(
    project: Project, client: TestClient
) -> None:
    root = project.project_root
    first, second = NOW - timedelta(hours=5), NOW - timedelta(hours=2)
    write_run(root, PHASE, "r1", first, minutes=60, result=blocked("the port is taken"))
    append_job(root, PHASE, _end_entry("j1", first + timedelta(minutes=10), tokens=500))
    append_job(root, PHASE, _end_entry("j2", first + timedelta(minutes=20), error_kind="crash"))
    append_event(root, PHASE, _merge_event(first + timedelta(minutes=30), "t1", "t2"))
    append_event(root, PHASE, _merge_event(first + timedelta(minutes=40), "t2"))
    write_run(root, PHASE, "r2", second, minutes=30, result=CANCELLED)
    append_job(root, PHASE, _end_entry("j3", second + timedelta(minutes=5), tokens=70))

    body = client.get("/api/runs").json()

    later, earlier = body["runs"]
    assert (later["run_id"], later["outcome"], later["tasks_merged"]) == ("r2", "cancelled", 0)
    assert later["next_run_at"] is None
    assert [job["tokens_total"] for job in later["jobs"]] == [70]
    assert (earlier["run_id"], earlier["cause"]) == ("r1", "Delivery stopped")
    assert earlier["detail"] == "the port is taken"
    assert earlier["tasks_merged"] == 2
    assert earlier["next_run_at"] == later["started_at"]
    assert [job["error_kind"] for job in earlier["jobs"]] == ["none", "crash"]
    [phase] = body["phases"]
    assert (phase["title"], phase["effort"], phase["state"]) == ("Phase one", EFFORT, "idle")
    assert (phase["runs"], phase["ended_runs_s"], phase["tokens_total"]) == (2, 5400, 570)


def test_a_stopped_phase_carries_the_prompt_that_resumes_it(
    project: Project, client: TestClient
) -> None:
    for hour in (3, 2):
        started = NOW - timedelta(hours=hour)
        write_run(project.project_root, PHASE, f"r{hour}", started, result=blocked("no compiler"))

    [phase] = client.get("/api/runs").json()["phases"]

    assert (phase["state"], phase["stops_in_a_row"]) == ("stopped", 2)
    assert "Reason: no compiler" in phase["prompt"]
    assert f"deliver {PHASE}" in phase["prompt"]


def test_a_live_run_shows_its_stage_and_its_open_job(project: Project, client: TestClient) -> None:
    root = project.project_root
    started = NOW - timedelta(minutes=20)
    _live_run(root, started, "verify")
    append_job(root, PHASE, _start_entry("done", started + timedelta(minutes=1)))
    append_job(root, PHASE, _end_entry("done", started + timedelta(minutes=3)))
    append_job(root, PHASE, _start_entry("open", started + timedelta(minutes=4)))

    body = client.get("/api/runs").json()

    [run] = body["runs"]
    assert (run["outcome"], run["ended_at"]) == ("running", None)
    assert [job["duration_s"] for job in run["jobs"]] == [120, None]
    [phase] = body["phases"]
    assert (phase["state"], phase["stage"], phase["prompt"]) == ("running", "verify", "")


def test_old_runs_are_counted_and_a_stopped_phase_stays(
    project: Project, client: TestClient
) -> None:
    started = NOW - timedelta(days=9)
    write_run(project.project_root, PHASE, "r1", started, result=blocked("no compiler"))

    body = client.get("/api/runs").json()

    assert (body["older"], body["runs"]) == (1, [])
    assert [phase["state"] for phase in body["phases"]] == ["stopped"]


def test_a_merged_pull_request_ends_the_wait_of_its_phase(project: Project) -> None:
    started, merged_at = NOW - timedelta(hours=3), NOW - timedelta(hours=1)
    write_run(project.project_root, PHASE, "r1", started, result=blocked("no compiler"))
    listed = GitHubPullRequest(
        7,
        "https://github.com/a/b/pull/7",
        "MERGED",
        False,
        merged_at,
        f"phase/{PHASE}",
        "abc",
        "feat: add filters",
        120,
        14,
    )
    create(
        project,
        "conductor:landing",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "number": 7,
            "url": listed.url,
            "head_sha": "abc",
            "result": "success",
        },
    )

    body = TestClient(create_app(project, lambda: (listed,))).get("/api/runs").json()

    [phase] = body["phases"]
    assert (phase["state"], phase["prompt"]) == ("merged", "")
    assert datetime.fromisoformat(phase["merged_at"]) == merged_at


def test_a_finished_run_leaves_its_phase_ready(project: Project, client: TestClient) -> None:
    write_run(project.project_root, PHASE, "r1", NOW - timedelta(hours=1), result=finished())

    [phase] = client.get("/api/runs").json()["phases"]

    assert phase["state"] == "ready"


def test_a_damaged_run_result_fails_the_page_with_its_path(
    project: Project, client: TestClient
) -> None:
    directory = write_run(project.project_root, PHASE, "r1", NOW, result=finished())
    (directory / "result.json").write_text("{", encoding="utf-8")

    response = client.get("/api/runs")

    assert response.status_code == 500
    assert "result.json" in response.json()["error"]
