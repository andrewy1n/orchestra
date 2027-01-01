"""The live view, the run story, and the endpoints that serve them."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from canon_support import create, make_project
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from orchestra.canon.project import Project
from orchestra.canon.types import JsonValue
from orchestra.conductor.agents.telemetry import (
    DeliverEvent,
    EventKind,
    JobEndEntry,
    JobStartEntry,
    RunState,
    RunStatus,
    append_event,
    append_job,
    phase_deliver_dir,
    write_run_state,
)
from orchestra.conductor.verification.levels.progress import CheckWatch, watch_checks
from orchestra.views.read.live import live_runs, phase_conversation, phase_story

PHASE = "p1"
START = datetime(2026, 12, 13, 7, 0, tzinfo=UTC)
REVIEW = """\
I read the whole diff.

```
verdict: NEEDS_WORK
findings:
  - task: phase
    kind: behavior-bug
    expected: The total includes the tax.
    observed: The total drops the tax.
    severity: major
    blocking: true
    requirement: R1
    trigger: Open the cart.
    consequence: A buyer pays too little.
    locations: shop/cart.py:12, shop/tax.py:3
integration:
  interfaces: Only the cart reads the total.
  assumptions: none
  invariants: none
  conflicts: none
```
"""


@pytest.fixture
def project(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "repo")
    create(project, "score:effort", "alpha", {"goal": "Ship", "kind": "deliver"})
    create(project, "score:phase", PHASE, {"title": "Cart", "ordinal": 1, "effort": "alpha"})
    return project


@pytest.fixture
def repo(project: Project) -> Path:
    return project.project_root


@pytest.fixture
def client(project: Project) -> TestClient:
    return TestClient(create_app(project))


def _at(minutes: float) -> str:
    return (START + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def _run(repo: Path, status: RunStatus = "running", *, minute: float = 0) -> None:
    write_run_state(
        repo,
        RunState(
            pid=os.getpid(),
            phase=PHASE,
            status=status,
            stage="build",
            started_at=_at(minute),
            updated_at=_at(minute),
        ),
    )


def _start(repo: Path, job: str, minute: float, role: str = "build") -> None:
    append_job(
        repo,
        PHASE,
        JobStartEntry(
            job_id=job,
            at=_at(minute),
            role=role,
            name=job,
            runner="claude",
            model="claude-sonnet-5-5",
            transcript_file=f"{job}.transcript",
        ),
    )


def _end(repo: Path, job: str, minute: float, role: str = "build") -> None:
    append_job(
        repo,
        PHASE,
        JobEndEntry(
            role=role,
            name=job,
            runner="claude",
            status="ok",
            error_kind="none",
            duration_s=60.0,
            pool=("claude",),
            policy="preference",
            dropped=(),
            tier_moves=(),
            job_id=job,
            at=_at(minute),
            tokens_total=10,
            cost_usd=0.5,
            transcript_file=f"{job}.transcript",
        ),
    )


def _event(
    repo: Path, minute: float, group: str, kind: EventKind, summary: str, **fields: JsonValue
) -> None:
    append_event(
        repo,
        PHASE,
        DeliverEvent(
            at=_at(minute), group=group, scope=PHASE, kind=kind, summary=summary, fields=fields
        ),
    )


def _say(repo: Path, job: str, *texts: str) -> None:
    lines = [
        json.dumps({"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}})
        for text in texts
    ]
    path = phase_deliver_dir(repo, PHASE) / f"{job}.transcript"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _watch(repo: Path) -> CheckWatch:
    watch = watch_checks(repo, PHASE, trigger="phase-verify", scope=PHASE, revision="r1")
    assert watch is not None
    return watch


def test_a_live_run_names_what_each_agent_does(repo: Path) -> None:
    _run(repo)
    _start(repo, "a", 1)
    _start(repo, "b", 2)
    _say(repo, "a", "I read the plan.", "Now I change the cart.")

    (run,) = live_runs(repo)

    assert [(step.title, step.model) for step in run.steps] == [
        ("Build a", "claude-sonnet-5-5"),
        ("Build b", "claude-sonnet-5-5"),
    ]
    first, second = run.steps
    assert first.doing is not None and first.doing.text == "Now I change the cart."
    assert second.doing is None


def test_a_live_check_run_counts_its_checks(repo: Path) -> None:
    _run(repo)
    watch = _watch(repo)
    watch.planned(("lint", "unit"))
    watch.finished(
        "lint", "pass", seconds=1.0, queued_s=0.0, reason="", reused=False, output="clean"
    )
    watch.started("unit")

    (run,) = live_runs(repo)
    (step,) = run.steps

    assert (step.title, step.checks_done, step.checks_total) == ("Phase checks", 1, 2)
    assert step.doing is not None and step.doing.text == "unit"


def test_a_finished_run_is_not_live(repo: Path) -> None:
    _run(repo, "done")
    _start(repo, "a", 1)

    assert live_runs(repo) == ()
    (step,) = phase_story(repo, PHASE, list).steps
    assert step.result == "interrupted"


def test_an_open_job_of_an_earlier_run_is_interrupted(repo: Path) -> None:
    _run(repo, minute=10)
    _start(repo, "old", 1)
    _start(repo, "new", 11)

    results = {step.title: step.result for step in phase_story(repo, PHASE, list).steps}

    assert results == {"Build old": "interrupted", "Build new": "running"}


def test_the_story_orders_steps_and_marks(repo: Path) -> None:
    _run(repo, "done")
    _start(repo, "a", 1)
    _end(repo, "a", 2)
    _say(repo, "a", "The cart adds the tax.\n\nMore detail.")
    _start(repo, "review", 3, role="review")
    _end(repo, "review", 4, role="review")
    _say(repo, "review", REVIEW)
    _event(repo, 2.5, "wave-1", "MERGE", "a merged")
    _event(repo, 4, "review", "VERIFY", "review: NEEDS_WORK", passed=False)

    story = phase_story(repo, PHASE, list)

    assert [(step.title, step.result, step.summary) for step in story.steps] == [
        ("Build a", "finished", "The cart adds the tax."),
        ("Review", "needs_work", "The total drops the tax."),
    ]
    assert [(mark.kind, mark.text) for mark in story.marks] == [("merge", "a merged")]
    assert story.cost_usd == 1.0
    assert not story.running


LINT = "ruff-check: fail\nruff-format: fail\nruff-check: fail\nRUF043 Pattern passed to match"


@pytest.mark.parametrize(
    ("summary", "line"),
    [
        (
            f"a: refused, fix 1 of 2: {LINT}",
            "a: refused, fix 1 of 2: ruff-check and ruff-format failed",
        ),
        (
            "a: refused, fix 2 of 2: task check test-impacted: fail: selected: exited 5; ====",
            "a: refused, fix 2 of 2: test-impacted failed",
        ),
        ("a: refused, fix 1 of 2: no report\nsee the log", "a: refused, fix 1 of 2: no report"),
        ("a: refused, fix 1 of 2: no report", "a: refused, fix 1 of 2: no report"),
        ("word " * 60, f"{'word ' * 47}word…"),
    ],
)
def test_a_mark_names_the_failed_checks_and_keeps_the_output_apart(
    repo: Path, summary: str, line: str
) -> None:
    _run(repo)
    _event(repo, 1, "build", "REFUSED", summary)
    mark = phase_story(repo, PHASE, list).marks[0]
    assert mark.text == line
    assert mark.detail == ("" if line == summary else summary)


def test_a_review_message_becomes_words_and_a_verdict(repo: Path) -> None:
    _run(repo, "done")
    _say(repo, "review", REVIEW)

    (entry,) = phase_conversation(repo, PHASE, "review.transcript", 0).entries

    assert entry.text == "I read the whole diff."
    assert entry.verdict is not None and not entry.verdict.passed
    (finding,) = entry.verdict.findings
    assert finding.blocking
    assert finding.observed == "The total drops the tax."
    assert finding.locations == ("shop/cart.py:12", "shop/tax.py:3")
    assert entry.verdict.notes[0].text == "Only the cart reads the total."


def test_a_malformed_verdict_stays_as_words(repo: Path) -> None:
    _run(repo, "done")
    _say(repo, "review", REVIEW.replace("blocking: true", "blocking: maybe"))

    (entry,) = phase_conversation(repo, PHASE, "review.transcript", 0).entries

    assert entry.verdict is None
    assert "blocking: maybe" in entry.text


def test_the_endpoints_serve_a_live_phase(repo: Path, client: TestClient) -> None:
    _run(repo)
    _start(repo, "a", 1)
    _say(repo, "a", "I read the plan.")

    live = client.get("/api/live")
    story = client.get("/api/deliver/story", params={"phase": PHASE})
    talk = client.get("/api/deliver/conversation", params={"phase": PHASE, "file": "a.transcript"})

    assert live.status_code == story.status_code == talk.status_code == 200
    assert live.json()["runs"][0]["phase"] == PHASE
    assert story.json()["steps"][0]["result"] == "running"
    assert talk.json()["entries"][0]["text"] == "I read the plan."
    later = client.get(
        "/api/deliver/conversation",
        params={"phase": PHASE, "file": "a.transcript", "offset": talk.json()["offset"]},
    )
    assert later.json()["entries"] == []


def test_the_check_endpoint_serves_the_end_of_an_output(repo: Path, client: TestClient) -> None:
    _run(repo)
    watch = _watch(repo)
    watch.planned(("unit",))
    watch.output("unit").write_text("line\n" * 60_000 + "FAILED\n", encoding="utf-8")
    run = client.get("/api/deliver/story", params={"phase": PHASE}).json()["steps"][0]["check_run"]

    found = client.get(
        "/api/deliver/check", params={"phase": PHASE, "run": run, "name": "unit"}
    ).json()

    assert found["truncated"] is True
    assert found["text"].startswith("line\n")
    assert found["text"].endswith("FAILED\n")


@pytest.mark.parametrize(
    "name", ["../run.json", "a/b.transcript", "..", "run.json", "/etc/passwd", "x.txt"]
)
def test_a_conversation_rejects_unsafe_names(repo: Path, client: TestClient, name: str) -> None:
    _run(repo)

    response = client.get("/api/deliver/conversation", params={"phase": PHASE, "file": name})

    assert response.status_code == 400


def test_a_conversation_rejects_a_link_out_of_the_phase(
    repo: Path, client: TestClient, tmp_path: Path
) -> None:
    _run(repo)
    secret = tmp_path / "secret.transcript"
    secret.write_text("secret\n", encoding="utf-8")
    (phase_deliver_dir(repo, PHASE) / "link.transcript").symlink_to(secret)

    response = client.get(
        "/api/deliver/conversation", params={"phase": PHASE, "file": "link.transcript"}
    )

    assert response.status_code == 400
    assert "secret" not in response.text


def test_a_missing_conversation_is_not_found(repo: Path, client: TestClient) -> None:
    _run(repo)

    response = client.get(
        "/api/deliver/conversation", params={"phase": PHASE, "file": "gone.transcript"}
    )

    assert response.status_code == 404
