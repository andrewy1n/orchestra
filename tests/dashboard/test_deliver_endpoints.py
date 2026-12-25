from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from canon_support import create, make_project
from deliver_runs_support import crashed, finished, write_run
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from dashboard.backend.server.service import deliver_version
from orchestra.canon.project import Project
from orchestra.conductor.agents.telemetry import (
    DeliverEvent,
    JobEndEntry,
    JobStartEntry,
    RunState,
    RunStatus,
    append_event,
    append_job,
    phase_deliver_dir,
    write_run_state,
)

EFFORT = "alpha"
PHASE = "p1"
STAMP = "2026-12-13T07:00:00Z"


@pytest.fixture
def project(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "repo")
    create(project, "score:effort", EFFORT, {"goal": "Ship", "kind": "deliver"})
    create(project, "score:phase", PHASE, {"title": "Phase one", "ordinal": 1, "effort": EFFORT})
    return project


@pytest.fixture
def client(project: Project) -> TestClient:
    return TestClient(create_app(project))


def _root(project: Project) -> Path:
    return project.project_root


def _run(status: RunStatus = "done") -> RunState:
    return RunState(
        pid=os.getpid(),
        phase=PHASE,
        status=status,
        stage="build",
        started_at=STAMP,
        updated_at=STAMP,
    )


def _event(summary: str = "wave started") -> DeliverEvent:
    return DeliverEvent(at=STAMP, group="wave-1", scope=EFFORT, kind="WAVE", summary=summary)


def _end() -> JobEndEntry:
    return JobEndEntry(
        role="build",
        name="t1",
        runner="claude",
        status="ok",
        error_kind="none",
        duration_s=3.0,
        pool=("claude",),
        policy="preference",
        dropped=(),
        tier_moves=(),
        job_id="j1",
        at=STAMP,
        tokens_total=10,
        cost_usd=0.5,
        transcript_file="j1.transcript",
    )


def _query(**extra: str) -> dict[str, str]:
    return {"effort": EFFORT, "phase": PHASE, **extra}


def test_deliver_returns_the_run_events_and_attempts(project: Project, client: TestClient) -> None:
    write_run_state(_root(project), _run())
    append_event(_root(project), PHASE, _event())
    append_job(_root(project), PHASE, _end())

    response = client.get("/api/deliver", params=_query())

    assert response.status_code == 200
    body = response.json()
    assert body["phase"] == PHASE
    assert body["run"]["status"] == "done"
    assert body["event_groups"][0]["group"] == "wave-1"
    assert body["event_groups"][0]["counts"] == [{"kind": "WAVE", "count": 1}]
    assert body["task_attempts"][0]["task"] == "t1"
    assert body["totals"]["cost_usd"] == 0.5
    assert body["runners"]["runners"][0]["state"] == "idle"


def test_deliver_rejects_a_phase_that_is_not_one_directory(client: TestClient) -> None:
    response = client.get("/api/deliver", params={"effort": EFFORT, "phase": ".."})

    assert response.status_code == 400
    assert "error" in response.json()


def test_deliver_rejects_a_corrupt_event_log(project: Project, client: TestClient) -> None:
    directory = phase_deliver_dir(_root(project), PHASE)
    directory.mkdir(parents=True)
    (directory / "events.jsonl").write_text("not json\n", encoding="utf-8")

    response = client.get("/api/deliver", params=_query())

    assert response.status_code == 500


def test_deliver_without_logs_is_empty_not_an_error(client: TestClient) -> None:
    response = client.get("/api/deliver", params=_query())

    assert response.status_code == 200
    body = response.json()
    assert body["run"] is None
    assert body["event_groups"] == []
    assert body["task_attempts"] == []


def test_deliver_unknown_effort_and_phase_are_not_found(client: TestClient) -> None:
    missing_effort = client.get("/api/deliver", params={"effort": "no-such", "phase": PHASE})
    missing_phase = client.get("/api/deliver", params={"effort": EFFORT, "phase": "no-such"})

    assert missing_effort.status_code == 404
    assert missing_phase.status_code == 404
    assert "error" in missing_effort.json()
    assert "error" in missing_phase.json()


def test_deliver_falls_back_to_canon_execution_reports(
    project: Project, client: TestClient
) -> None:
    create(
        project,
        "score:work-item",
        "t9",
        {"title": "T9", "assignee": "", "effort": EFFORT, "phase": PHASE},
    )
    create(
        project,
        "conductor:execution-report",
        "t9-report",
        {"work_item": "t9", "result": "pass", "verdict": "pass", "revision": "abc", "runner": "r"},
    )

    body = client.get("/api/deliver", params=_query()).json()

    assert [attempt["task"] for attempt in body["task_attempts"]] == ["t9"]
    assert body["task_attempts"][0]["running"] is False


def test_transcript_returns_the_file_text(project: Project, client: TestClient) -> None:
    directory = phase_deliver_dir(_root(project), PHASE)
    directory.mkdir(parents=True)
    (directory / "j1.transcript").write_text("hello\nworld\n", encoding="utf-8")

    response = client.get("/api/deliver/transcript", params=_query(file="j1.transcript"))

    assert response.status_code == 200
    assert response.json() == {"text": "hello\nworld\n", "truncated": False}


@pytest.mark.parametrize(
    "name",
    ["../run.json", "a/b.transcript", "..", "run.json", "/etc/passwd", "x.txt"],
)
def test_transcript_rejects_unsafe_names(project: Project, client: TestClient, name: str) -> None:
    directory = phase_deliver_dir(_root(project), PHASE)
    directory.mkdir(parents=True)
    (directory / "run.json").write_text("{}", encoding="utf-8")

    response = client.get("/api/deliver/transcript", params=_query(file=name))

    assert response.status_code == 400
    assert "error" in response.json()


def test_transcript_rejects_a_symlink_that_leaves_the_directory(
    project: Project, client: TestClient, tmp_path: Path
) -> None:
    directory = phase_deliver_dir(_root(project), PHASE)
    directory.mkdir(parents=True)
    outside = tmp_path / "secret.md"
    outside.write_text("secret", encoding="utf-8")
    (directory / "link.md").symlink_to(outside)

    response = client.get("/api/deliver/transcript", params=_query(file="link.md"))

    assert response.status_code == 400
    assert "secret" not in response.text


def test_transcript_for_a_missing_file_is_not_found(project: Project, client: TestClient) -> None:
    phase_deliver_dir(_root(project), PHASE).mkdir(parents=True)

    response = client.get("/api/deliver/transcript", params=_query(file="gone.transcript"))

    assert response.status_code == 404


def test_runners_lists_the_configured_pools(client: TestClient) -> None:
    response = client.get("/api/runners")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"tiers", "runners"}
    assert all(runner["state"] == "idle" for runner in body["runners"])


def test_token_is_stable_while_idle_and_changes_on_deliver_writes(
    project: Project, client: TestClient
) -> None:
    idle = client.get("/api/token").json()["token"]
    assert client.get("/api/token").json()["token"] == idle

    write_run_state(_root(project), _run("running"))
    started = client.get("/api/token").json()["token"]
    assert started != idle
    assert client.get("/api/token").json()["token"] == started

    append_event(_root(project), PHASE, _event())
    after_event = client.get("/api/token").json()["token"]
    assert after_event != started

    append_job(
        _root(project),
        PHASE,
        JobStartEntry(
            job_id="j2", at=STAMP, role="build", name="t2", runner="claude", event="start"
        ),
    )
    assert client.get("/api/token").json()["token"] != after_event


def test_snapshot_token_matches_the_token_endpoint(project: Project, client: TestClient) -> None:
    write_run_state(_root(project), _run("running"))

    token = client.get("/api/token").json()["token"]

    assert client.get("/api/snapshot").json()["token"] == token


def test_deliver_version_is_empty_outside_a_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "plain"
    root.mkdir()
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(root))

    assert deliver_version(root) == ""


def test_a_stopped_run_needs_you_until_the_next_run_finishes(
    project: Project, client: TestClient
) -> None:
    phase = project.find("score:phase", PHASE)
    assert phase is not None
    project.update(phase["id"], transition="in_progress")
    started = datetime(2026, 12, 20, 9, tzinfo=timezone.utc)
    write_run(_root(project), PHASE, "r1", started, result=crashed(PHASE, "the database is locked"))

    hub = client.get("/api/hub").json()

    [need] = hub["needs_you"]
    assert (need["kind"], need["phase"]) == ("run-stopped", PHASE)
    assert need["title"] == "Store locked: Phase one"
    [card] = hub["active_phases"]
    assert card["progress"]["blockers"]["items"] == ["the database is locked"]
    detail = client.get("/api/phase", params={"effort": EFFORT, "phase": PHASE}).json()
    assert detail["progress"] == card["progress"]

    write_run(_root(project), PHASE, "r2", started + timedelta(hours=1), result=finished())

    assert client.get("/api/hub").json()["needs_you"] == []


def test_a_corrupt_run_result_fails_the_hub_with_its_path(
    project: Project, client: TestClient
) -> None:
    started = datetime(2026, 12, 20, 9, tzinfo=timezone.utc)
    directory = write_run(_root(project), PHASE, "r1", started, result=finished())
    (directory / "result.json").write_text("{", encoding="utf-8")

    response = client.get("/api/hub")

    assert response.status_code == 500
    assert "result.json" in response.json()["error"]
