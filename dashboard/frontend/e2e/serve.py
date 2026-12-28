from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
from collections.abc import Generator
from contextlib import contextmanager, nullcontext
from datetime import UTC, datetime, timedelta, tzinfo
from io import BytesIO
from itertools import count
from pathlib import Path
from typing import Protocol
from unittest.mock import patch

import uvicorn
from fastapi import HTTPException
from PIL import Image

from dashboard.backend.server import schemas
from dashboard.backend.server.app import create_app
from dashboard.backend.server.pull_requests import PullRequestCache
from dashboard.backend.server.service import WriteError
from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.canon.workspace import Access, Workspace
from orchestra.conductor.agents.telemetry import (
    DeliverEvent,
    JobEndEntry,
    append_event,
    append_job,
    phase_deliver_dir,
)
from orchestra.conductor.agents.types import ErrorKind
from orchestra.conductor.landing.visual_report import (
    build_visual_report,
    report_subject,
    report_title,
)
from orchestra.conductor.verification.review.visual_evidence import ImagePair, VisualEvidence
from orchestra.score.planning.artifact_records import current_artifacts, publish
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.score.planning.phase import Phase
from orchestra.tools.git import Git

REPO_ROOT = Path(__file__).resolve().parents[3]
EFFORT = "e2e-alpha"
PHASE = "e2e-phase"
TASK = "e2e-task"
CHAIN_PHASE = "e2e-chain"
WIDE_PHASE = "e2e-wide"
DONE_PHASE = "e2e-done"
AREA = "e2e-area"
ARTIFACT_EFFORT = "e2e-artifacts"
ARTIFACT_PHASE = "artifact-contract"
ARTIFACT_IDEA = "artifact-review"
LIVE_SUBJECTS = ("gallery-live", "history-live")
BP_EFFORT = "e2e-bp"
BP_MILESTONE = "bp-m1"
BP_OLD = "bp-old"
BP_DONE = "bp-done"
BP_PLANNED = "bp-planned"
BP_BUILD = "bp-build"
BP_DRAFT = "bp-draft"
BP_MERGED = "bp-merged"
BP_LEGACY = "bp-legacy"
PR_URL = "https://github.com/e2e/e2e/pull/"
EXIT_CRITERIA = (
    "Blueprint pages render for every phase state.",
    "Artifacts stay isolated from the dashboard.",
    "Needs you lists a row for each kind.",
)
PAGE_HTML = (
    '<!doctype html><html><body><p id="out">pending</p><script>'
    "fetch('/api/token').then(function (r) { return r.text().then(function (t) {"
    "document.getElementById('out').textContent = 'READ ' + r.status + ' ' + t; }); })"
    ".catch(function (e) { document.getElementById('out').textContent = 'BLOCKED ' + e.name; });"
    "</script></body></html>\n"
)
POLICY = """\
[verify.unit]
runner = ["true", "{tests}", "{report}"]

[land]
adapter = "github-pr"
merge = "human"

[checks.tests]
kind = "dynamic"
command = "true"

[checks.review]
kind = "review"
plugin = "review"

[levels.phase]
trigger = "phase-verify"
budget = 60
checks = ["tests", "review"]
"""
GH_SCRIPT = """\
#!/bin/sh
case "$1" in
  --version) echo "gh version 2.50.0 (2024-04-01)" ;;
  pr) cat "$(dirname "$0")/pull-requests.json" ;;
  *) echo "unsupported: $*" >&2; exit 1 ;;
esac
"""
PHASE_SECTIONS = ("Problem", "Approach", "Exit criteria")
AREA_SECTIONS = ("Scope",)
BLUEPRINT_BODY = (
    "## Contract\n\n- **R1:** E2E first requirement.\n- **R2:** E2E second requirement.\n\n"
    "## Implementation Plan\n\nBuild it.\n"
)
SPEC_BODY = "\n\n".join(
    [
        "## Requirements\n\nR1: E2E first requirement\nR2: E2E second requirement",
        *(
            f"## {name}\n\nE2E {name}."
            for name in (
                "Acceptance criteria",
                "Constraints",
                "Non-goals",
                "Invariants",
                "Assumptions",
            )
        ),
    ]
)


SEEDED_AT = datetime(2026, 1, 5, 12, tzinfo=UTC)
SERVED_AT = SEEDED_AT + timedelta(minutes=30)


class FixedDatetime(datetime):
    @classmethod
    def now(cls, tz: tzinfo | None = None) -> datetime:
        return SERVED_AT.astimezone(tz)


@contextmanager
def seed_clock() -> Generator[None]:
    ticks = count()

    def now() -> str:
        return (SEEDED_AT + timedelta(seconds=next(ticks))).isoformat()

    with patch("orchestra.canon.record.now", now), patch("orchestra.canon.project.now", now):
        yield


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def check(result: subprocess.CompletedProcess[str]) -> None:
    if result.returncode != 0:
        sys.stderr.write(result.stdout + result.stderr)
        raise SystemExit(result.returncode)


def run(command: list[str], cwd: Path, env: dict[str, str]) -> None:
    check(subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True))


def seed(
    store_root: Path,
    env: dict[str, str],
    *,
    work_walkthrough: bool = False,
    blueprints: bool = False,
) -> None:
    git = Git(store_root, env=env)
    for args in (
        ("init", "-q"),
        ("config", "user.email", "e2e@example.com"),
        ("config", "user.name", "e2e"),
        ("commit", "--allow-empty", "-qm", "init"),
    ):
        result = git.run(*args)
        if result.returncode != 0:
            sys.stderr.write(result.stdout + result.stderr)
            raise SystemExit(result.returncode)
    run(
        [
            sys.executable,
            "-m",
            "orchestra.canon",
            "--root",
            str(store_root),
            "init",
            "--schemas",
            "score,conductor,tuner,composer",
        ],
        REPO_ROOT,
        env,
    )
    project = Workspace.resolve(store_root, access=Access.WRITE).open()

    def create(
        record_type: str,
        subject: str,
        payload: JsonObject,
        sections: tuple[str, ...] = (),
        body: str = "",
    ) -> None:
        if sections:
            body = "\n\n".join(f"## {name}\n\nE2E {name}." for name in sections)
        project.create(record_type=record_type, subject=subject, payload=payload, body=body or None)

    create("composer:area", AREA, {"title": "E2E area", "icon": "compass"}, AREA_SECTIONS)
    create("score:effort", EFFORT, {"goal": "Exercise the packaged dashboard", "kind": "deliver"})
    create("composer:placement", EFFORT, {"area": AREA})
    if work_walkthrough:
        create(
            "composer:idea",
            "work-walkthrough",
            {"status": "open", "kind": "deliver", "area": AREA},
            body="Package the dashboard.",
        )
    phase_body = (
        "\n\n".join(f"## {name}\n\nE2E {name}." for name in PHASE_SECTIONS) + "\n\n" + SPEC_BODY
    )
    create(
        "score:phase",
        PHASE,
        {"title": "E2E phase", "ordinal": 1, "effort": EFFORT, "weight": "light"},
        body=phase_body,
    )
    approved = b"Approved artifact bytes.\r\n"
    pin = seed_artifacts(project, create, approved)
    create(
        "score:blueprint",
        ARTIFACT_PHASE,
        {
            "phase": ARTIFACT_PHASE,
            "effort": ARTIFACT_EFFORT,
            "domain": "general",
            "requirements": ["R1", "R2"],
            "artifact_pins": [pin],
            "protected_paths": [],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(
                body_sections(BLUEPRINT_BODY)["Contract"], pinned_contents={pin: approved}
            ),
        },
        body=BLUEPRINT_BODY,
    )
    create(
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "general",
            "requirements": ["R1", "R2"],
            "artifacts": [],
            "protected_paths": [],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(body_sections(BLUEPRINT_BODY)["Contract"]),
        },
        body=BLUEPRINT_BODY,
    )
    create(
        "tuner:finding",
        "e2e-note",
        {
            "claim": "E2E finding",
            "basis": "A live finding is open.",
            "invalidated_when": "The entry is no longer needed.",
            "effort": EFFORT,
            "needs": "none",
        },
        ("Evidence", "Consequence", "Follow-up"),
    )

    def create_phase(subject: str, title: str, ordinal: int) -> None:
        create(
            "score:phase",
            subject,
            {"title": title, "ordinal": ordinal, "effort": EFFORT},
            PHASE_SECTIONS,
        )

    def create_task(subject: str, title: str, phase: str, depends_on: tuple[str, ...] = ()) -> None:
        payload: JsonObject = {
            "title": title,
            "phase": phase,
            "kind": "deliver",
            "assignee": "",
            "effort": EFFORT,
            "attempts": 0,
            "estimate_minutes": 0,
        }
        if depends_on:
            payload["depends_on"] = list(depends_on)
        create("score:work-item", subject, payload, ("Description",))

    def transition(record_type: str, subject: str, *states: str) -> None:
        if not states:
            return
        record = project.find(record_type, subject)
        if record is None:
            raise RuntimeError(f"Missing {record_type} fixture {subject}")
        for state in states:
            project.update(record["id"], record_type=record_type, transition=state)

    for subject, title in (
        (TASK, "E2E task"),
        (f"{TASK}-2", "E2E task 2"),
        (f"{TASK}-3", "E2E task 3"),
    ):
        create_task(subject, title, PHASE)

    create_phase(CHAIN_PHASE, "E2E chain phase", 2)
    chain = [f"{CHAIN_PHASE}-{index}" for index in range(1, 4)]
    for index, subject in enumerate(chain):
        create_task(
            subject,
            f"E2E chain task {index + 1}",
            CHAIN_PHASE,
            (chain[index - 1],) if index else (),
        )

    create_phase(WIDE_PHASE, "E2E wide phase", 3)
    for index in range(1, 6):
        create_task(f"{WIDE_PHASE}-{index}", f"E2E wide task {index}", WIDE_PHASE)

    create_phase(DONE_PHASE, "E2E done phase", 4)
    for index in range(1, 3):
        subject = f"{DONE_PHASE}-{index}"
        create_task(subject, f"E2E done task {index}", DONE_PHASE)
        transition("score:work-item", subject, "in_progress", "done")
    transition("score:phase", DONE_PHASE, "in_progress", "done")

    if blueprints:
        seed_blueprints(store_root, env, create, transition)
        seed_review_media(store_root)

    if work_walkthrough:
        transition("score:phase", PHASE, "in_progress")
        create(
            "score:effort", "e2e-beta", {"goal": "Exercise another Work card", "kind": "evaluate"}
        )
        create(
            "score:phase",
            "e2e-beta-phase",
            {"title": "E2E phase", "ordinal": 1, "effort": "e2e-beta"},
            PHASE_SECTIONS,
        )
        transition("score:phase", "e2e-beta-phase", "in_progress")

    if work_walkthrough:
        seed_repairs(project, git.head())

    seed_visual_report(project, store_root)


def seed_repairs(project: Project, head: str) -> None:
    for slug, title in (
        ("walkthrough-limit", "The walkthrough stops a delivery on a busy host"),
        ("gate-descent-read", "Read commands succeed when a gate descent read fails"),
        ("store-lock-label", "The Runs page labels a store lock as a crash"),
        ("timed-out-job", "A timed-out job leaves a test run alive"),
        ("refused-start", "A refused start leaves a branch for a merged phase"),
    ):
        effort = ARTIFACT_EFFORT if slug == "gate-descent-read" else EFFORT
        fields: JsonObject = {"effort": effort, "title": title, "source": "Delivery"}
        if slug == "walkthrough-limit":
            finding = project.create(
                record_type="tuner:finding",
                subject="walkthrough-budget",
                payload={
                    "claim": "The walkthrough records every screen before it checks the time budget.",
                    "basis": "A recorded walkthrough on a busy host",
                    "invalidated_when": "The recorder finishes within the budget on a busy host",
                    "effort": EFFORT,
                    "needs": "none",
                },
                body="## Evidence\n\nThe last screen starts after the time limit.\n\n## Consequence\n\nDelivery stops.\n\n## Follow-up\n\nShorten the walkthrough.",
            )
            fields.update(proof="visual", cause=finding["id"])
        elif slug == "refused-start":
            fields.update(
                resolution="works-as-intended",
                resolution_reason="The branch is retained for audit.",
            )
        repair = project.create(
            record_type="score:repair",
            subject=slug,
            payload=fields,
            body=f"## Observed\n\n{title}.\n\n## Expected\n\nThe workflow completes successfully.",
        )
        if slug not in {"gate-descent-read", "refused-start"}:
            run = project.create(
                record_type="tuner:check-run",
                subject=f"repair:{slug}",
                body="The command exits early.",
                payload={
                    "criterion_id": f"repair:{slug}",
                    "revision": head,
                    "effort": EFFORT,
                    "method": "check",
                    "signed_by": "e2e",
                    "result": "fail",
                    "repair": slug,
                    "runner": "uv run pytest tests/conductor/test_attention.py",
                },
            )
            project.update(
                repair["id"], payload={"repro": run["id"]}, expected_revision=repair["revision"]
            )

    for ordinal, slug, title in (
        (5, "walkthrough-limit", "Shorten the walkthrough"),
        (6, "timed-out-job", "Stop the whole job on a timeout"),
    ):
        phase = project.create(
            record_type="score:phase",
            subject=f"fix-{slug}",
            payload={"title": title, "ordinal": ordinal, "effort": EFFORT, "repairs": [slug]},
            body="## Problem\n\nDelivery stops.\n\n## Approach\n\nCorrect the failure.\n\n## Exit criteria\n\nDelivery completes.",
        )
        project.update(phase["id"], transition="in_progress")
    project.create(
        record_type="composer:idea",
        subject="stop-the-job",
        payload={
            "effort": EFFORT,
            "phase": "fix-timed-out-job",
            "status": "promoted",
            "kind": "deliver",
        },
        body="Stop every process when a job times out.",
    )
    project.create(
        record_type="conductor:landing",
        subject="fix-walkthrough-limit",
        payload={
            "phase": "fix-walkthrough-limit",
            "effort": EFFORT,
            "number": 17,
            "url": "https://github.com/e2e/dashboard/pull/17",
            "head_sha": head,
            "result": "success",
        },
    )


_WALKTHROUGH_WEBM = base64.b64decode(
    "GkXfo59ChoEBQveBAULygQRC84EIQoKEd2VibUKHgQJChYECGFOAZwEAAAAAAAKlEU2bdLpNu4tT"
    "q4QVSalmU6yBoU27i1OrhBZUrmtTrIHWTbuMU6uEElTDZ1OsggEnTbuMU6uEHFO7a1OsggKP7AEA"
    "AAAAAABZAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAVSalmsCrXsYMPQkBNgIxMYXZm"
    "NjEuMS4xMDBXQYxMYXZmNjEuMS4xMDBEiYhAj0AAAAAAABZUrmvMrgEAAAAAAABD14EBc8WIQCZC"
    "GovIY1icgQAitZyDdW5kiIEAhoVWX1ZQOIOBASPjg4QHc1lA4JSwgSC6gSCagQJVsIhVt4ECVbiB"
    "AhJUw2f6c3OfY8CAZ8iZRaOHRU5DT0RFUkSHjExhdmY2MS4xLjEwMHNz1WPAi2PFiEAmQhqLyGNY"
    "Z8igRaOHRU5DT0RFUkSHk0xhdmM2MS4zLjEwMCBsaWJ2cHhnyKFFo4hEVVJBVElPTkSHkzAwOjAw"
    "OjAxLjAwMDAwMDAwMAAfQ7Z1QOPngQCjvYEAAIDQAgCdASogACAAAEcIhYWIhYSIAgICdaoD+AII"
    "IQg9AP7/TRL//FhX8WFfxYV/8WFf/PzO7cX85gCjlYEAfQCxAQAFEKwAGAAYWC/0AAhwAKOVgQD6"
    "ALEBAAUQrAAYABhYL/QACHAAo5WBAXcAsQEABRCsABgAGFgv9AAIcACjlYEB9ACxAQAFEKwAGAAY"
    "WC/0AAhwAKOVgQJxALEBAAUQrAAYABhYL/QACHAAo5WBAu4AsQEABRCsABgAGFgv9AAIcACjlYED"
    "awCxAQAFEBAUYABhYL/QACHAABxTu2uRu4+zgQC3iveBAfGCAabwgQM="
)


RunJobSeed = tuple[str, str, float, int | None, ErrorKind]
REVIEW_JOB: RunJobSeed = ("review", "sonnet", 6, 310_000, "none")
FIX_JOB: RunJobSeed = ("fix", "sol", 9, 1_900_000, "none")
REPAIR_JOB: RunJobSeed = ("repair", "sol", 21, 4_200_000, "none")
BUILD_JOB: RunJobSeed = ("build", "sol", 34, 5_100_000, "none")
CRASHED_JOB: RunJobSeed = ("build", "grok", 2, None, "crash")
LIMITED_JOB: RunJobSeed = ("review", "sonnet", 1, None, "rate_limit")
REPAIR_LIMIT = "repair stopped (stalled): max repair rounds (3) reached"
WIDE_STOP = "The last review says: the list of failed tests can miss a test or repeat one."


def stopped(blocker: str) -> JsonObject:
    return {
        "ok": False,
        "exit_code": 1,
        "reason": "completed",
        "result": "draft",
        "blocker": blocker,
    }


def crashed(error: str) -> JsonObject:
    return {"ok": False, "exit_code": 2, "reason": "crashed", "error": error}


def finished(result: str) -> JsonObject:
    return {"ok": True, "exit_code": 0, "reason": "completed", "result": result, "blocker": ""}


CANCELLED: JsonObject = {"ok": False, "exit_code": 2, "reason": "cancelled", "error": "cancelled"}


def write_run(
    store_root: Path,
    phase: str,
    run_id: str,
    started: datetime,
    ended: datetime,
    result: JsonObject,
) -> None:
    directory = phase_deliver_dir(store_root, phase) / "runs" / run_id
    directory.mkdir(parents=True)
    ready: JsonObject = {"worker_pid": os.getpid(), "started_at": started.timestamp()}
    (directory / "ready.json").write_text(json.dumps(ready), encoding="utf-8")
    (directory / "worker.log").touch()
    path = directory / "result.json"
    path.write_text(json.dumps(result), encoding="utf-8")
    os.utime(path, (ended.timestamp(), ended.timestamp()))


def seed_runs(store_root: Path, now: datetime) -> None:
    """Seed the runs of three days. The last run of the wide phase stopped and waits."""
    merged, wide = BP_MERGED, WIDE_PHASE
    runs: tuple[tuple[str, float, float, JsonObject, str, int, tuple[RunJobSeed, ...]], ...] = (
        (BP_DONE, 220, 40, finished("merged"), "", 0, ()),
        (merged, 71, 9, crashed("database is locked"), "", 0, ()),
        (merged, 70, 88, stopped(REPAIR_LIMIT), "repair-stalled", 1, (BUILD_JOB, REPAIR_JOB)),
        (merged, 66, 3, stopped("the worktree has no node_modules"), "environment", 0, ()),
        (merged, 65, 52, stopped("the port is taken"), "environment", 0, (CRASHED_JOB,)),
        (merged, 62, 5, CANCELLED, "", 0, ()),
        (
            merged,
            48,
            26,
            stopped("R2 names a file that R1 forbids"),
            "contract-repo",
            0,
            (FIX_JOB,),
        ),
        (merged, 46, 74, stopped(REPAIR_LIMIT), "repair-stalled", 0, (REPAIR_JOB, REVIEW_JOB)),
        (merged, 43, 31, stopped("the checks refused the task"), "task-refused", 0, (LIMITED_JOB,)),
        (merged, 40, 106, finished("ready"), "", 1, (BUILD_JOB, FIX_JOB, REVIEW_JOB)),
        (merged, 28, 24, CANCELLED, "", 0, (REVIEW_JOB,)),
        (merged, 26, 44, finished("ready"), "", 0, (REVIEW_JOB,)),
        (merged, 25, 4, finished("merged"), "", 0, ()),
        (wide, 7, 2, crashed(f"{wide} depends on phase {CHAIN_PHASE}"), "", 0, ()),
        (wide, 6, 95, stopped(REPAIR_LIMIT), "repair-stalled", 2, (BUILD_JOB, REPAIR_JOB)),
        (wide, 1.5, 78, stopped(WIDE_STOP), "review-blocking", 0, (FIX_JOB, REVIEW_JOB)),
    )
    for index, (phase, hours, minutes, result, reason, merged_tasks, jobs) in enumerate(runs):
        started = now - timedelta(hours=hours)
        ended = started + timedelta(minutes=minutes)
        write_run(store_root, phase, f"run-{index:02}", started, ended, result)
        for number, (role, runner, length, tokens, fault) in enumerate(jobs):
            append_job(
                store_root,
                phase,
                JobEndEntry(
                    role=role,
                    name=f"{phase}-{role}",
                    runner=runner,
                    status="ok" if fault == "none" else "error",
                    error_kind=fault,
                    duration_s=length * 60,
                    pool=(runner,),
                    policy="round-robin",
                    dropped=(),
                    tier_moves=(),
                    job_id=f"run-{index:02}-{number}",
                    at=(started + timedelta(minutes=length * (number + 1))).isoformat(),
                    tokens_total=tokens,
                ),
            )
        if merged_tasks:
            names: list[JsonValue] = [f"{phase}-{task + 1}" for task in range(merged_tasks)]
            append_event(
                store_root,
                phase,
                DeliverEvent(
                    at=(ended - timedelta(minutes=2)).isoformat(),
                    group="build",
                    scope=phase,
                    kind="MERGE",
                    summary=f"merged {merged_tasks}",
                    fields={"merged": names},
                ),
            )
        if reason:
            append_event(
                store_root,
                phase,
                DeliverEvent(
                    at=ended.isoformat(),
                    group="finish",
                    scope=phase,
                    kind="BLOCKED",
                    summary="stopped",
                    fields={"reason": reason},
                ),
            )


def seed_visual_report(project: Project, store_root: Path) -> None:
    revision = "e2e0" * 10
    capture = store_root / ".e2e-visual-report"
    capture.mkdir()
    pairs: list[ImagePair] = []
    for width in (390, 1280):
        before = capture / f"home-{width}-before.png"
        after = capture / f"home-{width}.png"
        Image.new("RGB", (width, 8), "navy").save(before)
        Image.new("RGB", (width, 8), "teal").save(after)
        pairs.append(ImagePair(before, after))
    video = capture / "walkthrough.webm"
    video.write_bytes(_WALKTHROUGH_WEBM)
    html = build_visual_report(PHASE, revision, VisualEvidence(tuple(pairs), video, None))
    publish(
        project,
        report_subject(PHASE),
        Path(f"{report_subject(PHASE)}.html"),
        html,
        title=report_title(PHASE, revision),
        phase=PHASE,
    )


class Create(Protocol):
    def __call__(
        self,
        record_type: str,
        subject: str,
        payload: JsonObject,
        sections: tuple[str, ...] = (),
        body: str = "",
    ) -> None: ...


class Transition(Protocol):
    def __call__(self, record_type: str, subject: str, *states: str) -> None: ...


def seed_artifacts(project: Project, create: Create, approved: bytes) -> str:
    create("score:effort", ARTIFACT_EFFORT, {"goal": "Exercise artifact links", "kind": "deliver"})
    create(
        "score:phase",
        ARTIFACT_PHASE,
        {"title": "Artifact contract", "ordinal": 1, "effort": ARTIFACT_EFFORT},
        PHASE_SECTIONS,
    )
    create(
        "composer:idea",
        ARTIFACT_IDEA,
        {"status": "open", "kind": "deliver", "effort": ARTIFACT_EFFORT},
        body="Review the approved artifact.",
    )
    create(
        "composer:idea",
        "other-artifact-review",
        {"status": "open", "kind": "evaluate"},
        body="Review a different artifact.",
    )
    publish(
        project,
        "other-plan",
        Path("other-plan.txt"),
        b"Different artifact bytes.",
        idea="other-artifact-review",
    )
    for extension, source in (
        ("md", '# Fixture Markdown\n\n<img src=x onerror="alert(1)">\n'),
        (
            "html",
            PAGE_HTML.replace(
                "fetch('/api/token')",
                "try { top.document.title = 'Artifact script ran'; } catch {} "
                "try { top.location = '/artifact-navigation'; } catch {} "
                "fetch('/api/token')",
            ),
        ),
        (
            "mmd",
            'graph TD\nA["<img src=x onerror=alert(1)>"] --> B\nclick A "javascript:alert(1)"\n',
        ),
        ("json", '{"count":1}\n'),
        ("txt", "Plain artifact text.\n"),
        (
            "svg",
            '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16">'
            '<script>alert(1)</script><rect width="16" height="16"/></svg>',
        ),
    ):
        subject = f"fixture-{extension}"
        path = Path(f"{subject}.{extension}")
        initial = publish(project, subject, path, source.encode())
        if extension in {"md", "html", "mmd", "svg"}:
            publish(project, subject, path, (source + "\n").encode(), supersedes=initial["id"])
    for name in ("png", "jpeg", "webp"):
        buffer = BytesIO()
        Image.new("RGB", (16, 16), "blue").save(buffer, name.upper())
        publish(project, f"fixture-{name}", Path(f"fixture-{name}.{name}"), buffer.getvalue())
    for subject in LIVE_SUBJECTS:
        publish(project, subject, Path(f"{subject}.txt"), b"draft", title=f"{subject} draft")

    path = Path("plan.txt")
    pinned = publish(
        project,
        "plan.v1",
        path,
        approved,
        title="Plan draft",
        effort=ARTIFACT_EFFORT,
        phase=ARTIFACT_PHASE,
        idea=ARTIFACT_IDEA,
    )["id"]
    publish(
        project, "plan.v1", path, b"Newer artifact bytes.", title="Plan update", supersedes=pinned
    )
    return pinned


REVIEW_HEAD = "e2e1" * 10
REVIEW_PHASE = BP_BUILD
REVIEW_STATES = ("ready", "running", "auto", "blocked", "merged", "noui", "single-demo", "refused")
REVIEW_DEFAULTS: dict[str, tuple[str, int]] = {
    BP_DRAFT: ("draft", 12),
    BP_MERGED: ("merged", 14),
    BP_DONE: ("merged", 11),
}
REVIEW_CHECKS = (
    ("test-contracts", 333),
    ("test-deliver", 213),
    ("e2e", 205),
    ("test-conductor", 184),
    ("test-dashboard", 157),
    ("test-integration", 108),
    ("web", 96),
    ("test-tuner", 78),
    ("test-guards", 78),
    ("types", 49),
    ("test-evals", 44),
    ("test-stage-views", 43),
    ("test-canon", 43),
    ("test-packaging", 41),
    ("wheel", 36),
    ("test-installer", 34),
    ("test-composer", 30),
    ("test-score", 28),
    ("test-tools", 23),
    ("test-skills", 19),
    ("checks", 18),
)
REVIEW_SCREENS = (
    ("home", 0.0, "unchanged"),
    ("areas", 0.15, "changed"),
    ("area", 0.3, "changed"),
    ("effort", 0.5, "new"),
    ("phase-plan", 0.7, "changed"),
    ("ideas", 0.9, "unchanged"),
)
REVIEW_WIDTHS = {"1280": (1280, 860), "390": (390, 760)}
REVIEW_OPENED = datetime(2026, 1, 5, 11, 2, tzinfo=UTC)
REVIEW_PUSHED = REVIEW_OPENED + timedelta(minutes=18)
REVIEW_MERGED = REVIEW_OPENED + timedelta(minutes=28)
REVIEW_STATE: dict[str, str] = {}
UI_DIFF = (
    ("components", 12, 163, 224),
    ("styles", 8, 136, 418),
    ("tests", 14, 90, 100),
    ("other", 5, 27, 24),
)
PLAIN_DIFF = (("tests", 3, 140, 2), ("code", 2, 19, 5), ("docs", 1, 24, 26))
DRAFT_DIFF = (("code", 2, 12, 3),)


def seed_review_media(store_root: Path) -> None:
    directory = phase_deliver_dir(store_root, REVIEW_PHASE) / "visual" / REVIEW_HEAD
    directory.mkdir(parents=True)
    files = ["walkthrough.webm"]
    screens: list[JsonObject] = []
    for name, _start, state in REVIEW_SCREENS:
        images: JsonObject = {}
        for width, size in REVIEW_WIDTHS.items():
            after = f"{name}-{width}-after.webp"
            Image.new("RGB", size, "teal").save(directory / after, format="WEBP")
            files.append(after)
            before: str | None = None
            if state == "changed":
                before = f"{name}-{width}-before.webp"
                Image.new("RGB", size, "navy").save(directory / before, format="WEBP")
                files.append(before)
            images[width] = {"before": before, "after": after}
        screens.append({"name": name, "state": state, "images": images})
    (directory / "walkthrough.webm").write_bytes(_WALKTHROUGH_WEBM)
    manifest: dict[str, object] = {
        "revision": REVIEW_HEAD,
        "digest": "e2e",
        "video": "walkthrough.webm",
        "chapters": [{"screen": name, "start": start} for name, start, _state in REVIEW_SCREENS],
        "screens": screens,
        "files": sorted(files),
    }
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def review_checks(state: str) -> list[JsonObject]:
    rows: list[JsonObject] = []
    for index, (name, seconds) in enumerate(sorted(REVIEW_CHECKS, key=lambda row: row[1])):
        started = REVIEW_PUSHED
        done = state in ("ready", "noui", "single-demo", "merged") or (
            state in ("running", "auto") and index < 15
        )
        running = state in ("running", "auto") and 15 <= index < 19
        if done:
            end = started + timedelta(seconds=seconds)
            rows.append(
                {
                    "name": name,
                    "source": "ci",
                    "state": "pass",
                    "url": f"{PR_URL}242/checks/{name}",
                    "duration_seconds": seconds,
                    "started_at": started.isoformat(),
                    "completed_at": end.isoformat(),
                }
            )
        else:
            rows.append(
                {
                    "name": name,
                    "source": "ci",
                    "state": "pending" if running else "missing",
                    "url": "",
                    "duration_seconds": seconds // 2 if running else None,
                    "started_at": started.isoformat() if running else None,
                    "completed_at": None,
                }
            )
    return rows


def review_demos(head: str, *, single: bool) -> schemas.ReviewDemoManifest:
    scenarios = [
        schemas.ReviewDemoScenario(
            id="deleted-source",
            title="Deleted source lookup",
            short="Deleted source",
            trigger="GET /api/sources/deleted",
            summary_before="500 Internal Server Error",
            summary_after="404 Not Found",
            changed=True,
            kind="http",
            before='HTTP/1.1 500 Internal Server Error\n{"error":"missing file"}',
            after='HTTP/1.1 404 Not Found\n{"error":"source not found"}',
        ),
        schemas.ReviewDemoScenario(
            id="updater-report",
            title="Updater report",
            short="Updater report",
            trigger="Open the updater report after a refresh.",
            summary_before="Token missing",
            summary_after="Refresh complete",
            changed=True,
            kind="html",
            before="<p>Token missing</p>",
            after="<p>Refresh complete</p>",
        ),
    ]
    return schemas.ReviewDemoManifest(
        revision=head,
        base="b" * 40,
        digest=f"seed-{single}",
        probe="sources",
        scenarios=scenarios[:1] if single else scenarios,
    )


def review_response(
    state: str, number: int = 242, *, ui: bool = True
) -> schemas.PhaseReviewResponse:
    head = REVIEW_HEAD
    draft = state == "draft"
    merged = state == "merged"
    running = state in ("running", "auto")
    blocked = state == "blocked"
    plain = state in ("noui", "single-demo")
    diff = DRAFT_DIFF if draft else PLAIN_DIFF if plain else UI_DIFF
    findings: list[JsonObject] = []
    if blocked:
        findings.append(
            {
                "task": "review-page",
                "kind": "focus",
                "severity": "major",
                "expected": "Every control shows a focus ring.",
                "observed": "The close button of the idea panel shows no focus ring.",
                "blocking": True,
                "locations": ["dashboard/frontend/src/lib/screens/ConfirmModal.svelte:31"],
            }
        )
    if not (draft or plain):
        findings.append(
            {
                "task": "review-page",
                "kind": "layout",
                "severity": "minor",
                "expected": "The page keeps its height.",
                "observed": "The effort page is 267 px taller on a phone than before.",
                "blocking": False,
                "locations": ["dashboard/frontend/src/lib/screens/shared.css:14"],
            }
        )
    reasons: list[JsonObject]
    if merged:
        reasons = [{"kind": "pull-request-closed", "detail": "pull request is no longer open"}]
    elif draft:
        reasons = [{"kind": "draft", "detail": "pull request is a Draft"}]
    elif blocked:
        reasons = [{"kind": "human-findings", "detail": "1 problem to fix"}]
    elif running:
        reasons = [{"kind": "ci-pending", "detail": "4 checks are running"}]
    else:
        reasons = [{"kind": "human-policy", "detail": "land.merge is human"}]
    has_media = ui and not (draft or plain)
    media: JsonObject | None = None
    if has_media:
        media = {
            "revision": head,
            "video": "walkthrough.webm",
            "files": [],
            "chapters": [
                {"screen": name, "start": start} for name, start, _state in REVIEW_SCREENS
            ],
            "screens": [
                {
                    "name": name,
                    "state": kind,
                    "images": {
                        width: {
                            "before": f"{name}-{width}-before.webp" if kind == "changed" else None,
                            "after": f"{name}-{width}-after.webp",
                        }
                        for width in REVIEW_WIDTHS
                    },
                }
                for name, _start, kind in REVIEW_SCREENS
            ],
        }
    action: str | None = None
    if state in ("ready", "noui", "single-demo", "running", "refused"):
        action = "merge"
    elif state == "auto":
        action = "cancel"
    body: dict[str, object] = {
        "github_state": "available",
        "pull_request": {
            "number": number,
            "title": "fix: test deleted sources and give the dashboard updater its token"
            if plain
            else "feat(dashboard): give every page the shared Work style",
            "url": f"{PR_URL}{number}",
            "state": "MERGED" if merged else "OPEN",
            "is_draft": draft,
            "head_sha": head,
            "created_at": REVIEW_OPENED.isoformat(),
            "updated_at": REVIEW_PUSHED.isoformat(),
            "merged_at": REVIEW_MERGED.isoformat() if merged else None,
            "closed_at": REVIEW_MERGED.isoformat() if merged else None,
            "merge_commit": "d0a90cd" + "0" * 33 if merged else None,
        },
        "diff": [
            {"group": group, "files": files, "additions": added, "deletions": removed}
            for group, files, added, removed in diff
        ],
        "checks": [] if draft else review_checks(state),
        "review_state": "no-review" if draft else "available",
        "review": None
        if draft
        else {
            "verdict": "NEEDS_WORK" if blocked else "PASS",
            "head": head,
            "findings": findings,
        },
        "media_state": "available" if media else "no-ui-change",
        "media": media,
        "merge_decision": {
            "head": head,
            "decision": "wait-for-human"
            if state in ("ready", "noui", "single-demo", "auto", "refused")
            else "blocked",
            "reasons": reasons,
            "pending_ci": running,
        },
        "request_state": "requested" if state == "auto" else "none",
        "requested_head": head if state == "auto" else None,
        "merge_action": action,
    }
    if plain:
        body.update(
            demo_state="available",
            demos=review_demos(head, single=state == "single-demo"),
            attention=[
                {
                    "tag": "Notice",
                    "tone": "warn",
                    "summary": "Updater token required",
                    "details": ["The dashboard updater reads the token on startup."],
                },
            ],
            change_map=[
                {
                    "name": "Source lookup",
                    "summary": "Handles deleted sources.",
                    "files": ["dashboard/backend/sources.py"],
                },
            ],
            audit=schemas.ReviewAudit(
                passed=21,
                total=21,
                head=head,
                base="b" * 40,
                review_verdict="PASS",
                receipts=[
                    schemas.ReviewAuditReceipt(
                        name="Deleted source lookup",
                        dimension="Block",
                        status="pass",
                        record_id="check-sources",
                    )
                ],
            ),
        )
    return schemas.PhaseReviewResponse.model_validate(body)


def no_pull_request() -> schemas.PhaseReviewResponse:
    return schemas.PhaseReviewResponse(
        github_state="no-pull-request",
        review_state="no-review",
        media_state="no-ui-change",
        request_state="none",
    )


def fake_phase_review(
    _project: Project, phase: Phase, _records: list[Record], _cache: object
) -> schemas.PhaseReviewResponse:
    state = REVIEW_STATE.get(phase.subject)
    if state is not None:
        return review_response(state)
    if phase.subject in REVIEW_DEFAULTS:
        default, number = REVIEW_DEFAULTS[phase.subject]
        return review_response(default, number, ui=False)
    return no_pull_request()


def fake_start_merge(
    _project: Project, body: schemas.PhaseMergeRequest
) -> schemas.PhaseMergeResponse:
    state = REVIEW_STATE.get(body.phase)
    if state == "refused":
        raise WriteError("Merge refused: the head changed on GitHub. Reload the page.", 409)
    moves = {
        ("ready", "merge"): "merged",
        ("running", "merge"): "auto",
        ("auto", "cancel"): "running",
    }
    if state is None or (state, body.action) not in moves or body.head != REVIEW_HEAD:
        raise WriteError("Merge refused: no request is possible in this state.", 409)
    REVIEW_STATE[body.phase] = moves[(state, body.action)]
    return schemas.PhaseMergeResponse(ok=True)


def serve_seeded(port: int, fixed_clock: bool) -> None:
    if fixed_clock:
        for module in ("dashboard.backend.server.service", "orchestra.views.read.snapshot"):
            patch(f"{module}.datetime", FixedDatetime).start()
    patch("dashboard.backend.review.phase_review", fake_phase_review).start()
    patch("dashboard.backend.server.app.start_merge", fake_start_merge).start()
    target = Workspace.resolve(Path.cwd(), access=Access.WRITE).open()
    pull_requests = PullRequestCache(target.project_root)
    app = create_app(target, pull_requests.current, pull_request_state=pull_requests.state)

    @app.post("/__e2e__/review/{subject}")
    def set_review_state(subject: str, state: str) -> dict[str, str]:
        if state == "default":
            REVIEW_STATE.pop(subject, None)
        elif state in REVIEW_STATES:
            REVIEW_STATE[subject] = state
        else:
            raise HTTPException(status_code=404)
        return {"state": state}

    @app.post("/__e2e__/publish/{subject}")
    def publish_fixture(subject: str, revision: str) -> dict[str, str]:
        if subject not in LIVE_SUBJECTS:
            raise HTTPException(status_code=404)
        current = next(
            record for record in current_artifacts(target) if record["subject"] == subject
        )
        if current["id"] != revision:
            raise HTTPException(status_code=409)
        created = publish(
            target,
            subject,
            Path(f"{subject}.txt"),
            b"update",
            title=f"{subject} update",
            supersedes=revision,
        )
        return {"revision": created["id"]}

    # create_app mounts the UI at /, which would otherwise match this route first.
    for _ in range(2):
        app.router.routes.insert(0, app.router.routes.pop())
    uvicorn.run(app, host="127.0.0.1", port=port)


def pull_request_row(
    number: int,
    branch: str,
    *,
    title: str = "",
    merged_at: datetime | None = None,
    draft: bool = False,
    size: tuple[int, int] = (120, 14),
) -> dict[str, object]:
    return {
        "number": number,
        "state": "MERGED" if merged_at else "OPEN",
        "isDraft": draft,
        "mergedAt": merged_at.strftime("%Y-%m-%dT%H:%M:%SZ") if merged_at else None,
        "url": f"{PR_URL}{number}",
        "headRefName": branch,
        "headRefOid": "abc",
        "isCrossRepository": False,
        "title": title or f"Merge {branch}",
        "additions": size[0],
        "deletions": size[1],
    }


def blueprint_body(plan: str) -> str:
    return (
        "## Contract\n\n### Requirements\n\n"
        "- **R1:** The stepper shows every stage.\n"
        "- **R2:** The tabs show the contract.\n\n"
        "### Proof intent\n\n"
        "- R1: Playwright checks the stepper.\n"
        "- R2: Playwright opens each tab.\n\n"
        "### Non-goals\n\n- No edits from the page.\n\n"
        "### Diagrams\n\n```mermaid\nflowchart LR\n  contract --> tabs\n```\n\n"
        f"## Implementation Plan\n\n{plan}\n"
    )


PLAN_TEXT = (
    "### Touchpoints\n\n- `e2e/serve.py` seeds the store.\n\n"
    "```mermaid\nflowchart LR\n  plan --> build --> verify\n```"
)


def write_worktree_files(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


def seed_blueprints(
    store_root: Path, env: dict[str, str], create: Create, transition: Transition
) -> None:
    def git(cwd: Path, *args: str) -> str:
        result = Git(cwd, env=env).run(*args)
        if result.returncode != 0:
            sys.stderr.write(result.stdout + result.stderr)
            raise SystemExit(result.returncode)
        return result.stdout.strip()

    (store_root / "orchestra.toml").write_text(POLICY, encoding="utf-8")
    write_worktree_files(
        store_root,
        {
            "design/page.html": PAGE_HTML,
            "design/notes.md": "# Notes\n\nPinned notes.\n",
            "design/secret.md": "Not pinned.\n",
        },
    )
    git(store_root, "branch", "-M", "main")
    git(store_root, "add", "-f", "design")
    git(store_root, "commit", "-qm", "design files")
    main_head = git(store_root, "rev-parse", "HEAD")

    def worktree(phase: str, files: dict[str, str]) -> str:
        path = store_root / ".worktrees" / phase
        git(store_root, "worktree", "add", "-q", "-b", f"phase/{phase}", str(path))
        write_worktree_files(path, files)
        git(path, "add", "-f", ".")
        git(path, "commit", "--allow-empty", "-qm", f"{phase} files")
        return git(path, "rev-parse", "HEAD")

    create("score:effort", BP_EFFORT, {"goal": "Show blueprint pages", "kind": "deliver"})
    create(
        "score:milestone",
        BP_MILESTONE,
        {"title": "Blueprint views", "ordinal": 1, "effort": BP_EFFORT},
        body="## Goal\n\nShow every blueprint state.\n\n### Settled decisions\n\n"
        "- **One page per phase.** Tabs split the detail.\n\n## Exit criteria\n\n"
        + "\n".join(f"- {text}" for text in EXIT_CRITERIA),
    )

    def phase(
        subject: str,
        title: str,
        ordinal: int,
        body: str,
        *states: str,
        milestone: str = "",
        depends_on: tuple[str, ...] = (),
    ) -> None:
        payload: JsonObject = {"title": title, "ordinal": ordinal, "effort": BP_EFFORT}
        if milestone:
            payload["milestone"] = milestone
        if depends_on:
            payload["depends_on"] = list(depends_on)
        create("score:phase", subject, payload, body=body)
        transition("score:phase", subject, *states)

    def blueprint(subject: str, artifacts: list[str], plan: str = PLAN_TEXT) -> None:
        body = blueprint_body(plan)
        create(
            "score:blueprint",
            subject,
            {
                "phase": subject,
                "effort": BP_EFFORT,
                "domain": "general",
                "requirements": ["R1", "R2"],
                "artifacts": [*artifacts],
                "protected_paths": [],
                "template_version": 1,
                "contract_sha256": compute_contract_sha256(body_sections(body)["Contract"]),
            },
            body=body,
        )

    def work_item(
        subject: str,
        phase_subject: str,
        requirement: str,
        *states: str,
        depends_on: tuple[str, ...] = (),
    ) -> None:
        payload: JsonObject = {
            "title": f"Work {subject}",
            "phase": phase_subject,
            "kind": "deliver",
            "assignee": "agent",
            "effort": BP_EFFORT,
            "requirements": [requirement],
            "attempts": 0,
            "estimate_minutes": 0,
        }
        if depends_on:
            payload["depends_on"] = list(depends_on)
        create("score:work-item", subject, payload, ("Description",))
        transition("score:work-item", subject, *states)

    def check_run(phase_subject: str, check_name: str, revision: str, result: str) -> None:
        review = check_name == "review"
        create(
            "tuner:check-run",
            phase_subject,
            {
                "phase": phase_subject,
                "effort": BP_EFFORT,
                "criterion_id": f"{phase_subject}-{check_name}",
                "check": check_name,
                "trigger": "phase-verify",
                "revision": revision,
                "result": result,
                "method": "review" if review else "check",
                "evidence_kind": "review" if review else "integration",
                "signed_by": "",
                "runner": "orchestra",
            },
        )

    def landing(phase_subject: str, number: int, head: str) -> None:
        create(
            "conductor:landing",
            phase_subject,
            {
                "phase": phase_subject,
                "effort": BP_EFFORT,
                "number": number,
                "url": f"{PR_URL}{number}",
                "head_sha": head,
                "result": "success",
            },
        )

    sections = (
        "\n\n".join(f"## {name}\n\nE2E {name}." for name in PHASE_SECTIONS)
        + "\n\n## Landing\n\nBase: main"
    )
    phase(
        BP_OLD, "Phase before Outcomes", 1, sections, "in_progress", "done", milestone=BP_MILESTONE
    )
    outcome = (
        "\n\n## Outcome\n\n### Landed\n\n- Blueprint pages landed.\n\n"
        "### Deviations\n\n- Deviation one.\n- Deviation two.\n\n"
        "### Deferred\n\n- Deferred one.\n\n"
        f"### Met exit criteria\n\n- {EXIT_CRITERIA[0]}\n"
    )
    phase(
        BP_DONE,
        "Finished blueprint phase",
        2,
        sections + outcome,
        "in_progress",
        "done",
        milestone=BP_MILESTONE,
    )
    blueprint(BP_DONE, ["design/page.html", "design/notes.md"])
    work_item(f"{BP_DONE}-1", BP_DONE, "R1", "in_progress", "done")
    work_item(f"{BP_DONE}-2", BP_DONE, "R2", "in_progress", "done")
    for name in ("tests", "review"):
        check_run(BP_DONE, name, main_head, "pass")
    landing(BP_DONE, 11, main_head)

    phase(BP_PLANNED, "Planned blueprint phase", 3, sections)
    blueprint(BP_PLANNED, [])

    phase(BP_BUILD, "Building blueprint phase", 4, sections, "in_progress")
    blueprint(BP_BUILD, ["design/page.html", "design/flow.mmd"])
    round_one = worktree(BP_BUILD, {"design/flow.mmd": "flowchart LR\n  idea --> page\n"})
    build_tree = store_root / ".worktrees" / BP_BUILD
    write_worktree_files(build_tree, {"design/round-two.txt": "second repair result\n"})
    git(build_tree, "add", "-f", "design/round-two.txt")
    git(build_tree, "commit", "-qm", "second repair result")
    round_two = git(build_tree, "rev-parse", "HEAD")
    work_item(f"{BP_BUILD}-1", BP_BUILD, "R1", "in_progress", "done")
    work_item(f"{BP_BUILD}-2", BP_BUILD, "R2", "in_progress", depends_on=(f"{BP_BUILD}-1",))
    check_run(BP_BUILD, "tests", main_head, "fail")
    check_run(BP_BUILD, "review", main_head, "pass")
    check_run(BP_BUILD, "tests", round_one, "fail")
    check_run(BP_BUILD, "review", round_one, "pass")
    check_run(BP_BUILD, "tests", round_two, "pass")
    check_run(BP_BUILD, "review", round_two, "fail")
    create(
        "conductor:repair-pass",
        f"{BP_BUILD}-r1",
        {
            "phase": BP_BUILD,
            "effort": BP_EFFORT,
            "round": 1,
            "base_revision": main_head,
            "result_revision": round_one,
            "lanes": ["core"],
            "duration_s": 90,
            "failure_fingerprints": ["f"],
            "outcome": "partial",
        },
        body="## Summary\n\nStill failing.\n",
    )
    create(
        "conductor:repair-pass",
        f"{BP_BUILD}-r2",
        {
            "phase": BP_BUILD,
            "effort": BP_EFFORT,
            "round": 2,
            "base_revision": round_one,
            "result_revision": round_two,
            "lanes": ["review"],
            "duration_s": 40,
            "failure_fingerprints": ["g"],
            "outcome": "stalled",
        },
        body="## Summary\n\nNo diff.\n",
    )

    phase(
        BP_DRAFT,
        "Drafted blueprint phase",
        5,
        sections,
        "in_progress",
        depends_on=(BP_PLANNED,),
    )
    blueprint(BP_DRAFT, [])
    work_item(f"{BP_DRAFT}-1", BP_DRAFT, "R1")

    phase(BP_MERGED, "Merged blueprint phase", 6, sections, "in_progress")
    blueprint(BP_MERGED, ["design/notes.md"])
    merged_head = worktree(BP_MERGED, {})
    work_item(f"{BP_MERGED}-1", BP_MERGED, "R1", "in_progress", "done")
    work_item(f"{BP_MERGED}-2", BP_MERGED, "R2", "in_progress", "done")
    check_run(BP_MERGED, "tests", merged_head, "pass")
    landing(BP_MERGED, 14, merged_head)
    create(
        "conductor:proof-packet",
        BP_MERGED,
        {
            "phase": BP_MERGED,
            "effort": BP_EFFORT,
            "revision": merged_head,
            "base": "main",
            "kind": "claims",
        },
        body=(
            "## Summary\n\nMerged blueprint phase proof.\n\n"
            "## Verified (Block)\n\n- tests passed at head.\n\n"
            "## Surface (Human Eyes)\n\nNo trust-surface edits.\n\n"
            "## Advisory\n\nNone.\n\n"
            "## Diff\n\n```diff\n+" + "x" * 200 + "\n```\n"
        ),
    )

    phase(BP_LEGACY, "Phase without a blueprint", 7, sections, "in_progress")


SHIPPED_CHANGES = (
    ("feat(dashboard): remember the last filter", 3, (184, 22)),
    ("fix(canon): wait for a locked replica at open", 5, (71, 3)),
    ("refactor(dashboard): keep the graph styles with their components", 6, (649, 612)),
    ("feat(deliver): run a setup command in each new worktree", 27, (304, 10)),
    ("perf(canon): stop reading every record on each write", 29, (107, 88)),
    ("docs: add the MIT license", 30, (26, 2)),
    ("chore(deliver): raise the agent job timeout to one hour", 31, (1, 1)),
    ("fix(dashboard): render markdown tables and rework the artifact viewer", 52, (801, 340)),
    ("Update the project notes", 53, (12, 4)),
)


def write_fake_gh(bin_dir: Path, now: datetime) -> None:
    script = bin_dir / "gh"
    script.write_text(GH_SCRIPT, encoding="utf-8")
    script.chmod(0o755)
    rows = [
        pull_request_row(11, f"phase/{BP_DONE}", merged_at=now - timedelta(hours=50)),
        pull_request_row(12, f"phase/{BP_DRAFT}", draft=True),
        pull_request_row(14, f"phase/{BP_MERGED}", merged_at=now - timedelta(hours=24.9)),
        *(
            pull_request_row(
                20 + index,
                f"change-{index}",
                title=title,
                merged_at=now - timedelta(hours=hours),
                size=size,
            )
            for index, (title, hours, size) in enumerate(SHIPPED_CHANGES)
        ),
    ]
    (bin_dir / "pull-requests.json").write_text(json.dumps(rows), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve the dashboard on a seeded temporary store")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--work-walkthrough", action="store_true")
    parser.add_argument("--blueprints", action="store_true")
    parser.add_argument("--serve-seeded", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--fixed-clock", action="store_true")
    args = parser.parse_args()
    if args.serve_seeded:
        serve_seeded(args.port, args.fixed_clock)
        return 0
    port = args.port or free_port()

    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            filter(None, [str(REPO_ROOT), os.environ.get("PYTHONPATH", "")])
        ),
    }
    store_root = Path(tempfile.mkdtemp(prefix="dashboard-e2e-"))
    bin_dir = Path(tempfile.mkdtemp(prefix="dashboard-e2e-bin-"))
    server: subprocess.Popen[bytes] | None = None

    def stop(_signum: int, _frame: object) -> None:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    now = SERVED_AT if args.fixed_clock else datetime.now(UTC)
    try:
        with seed_clock() if args.fixed_clock else nullcontext():
            if args.work_walkthrough or args.blueprints:
                seed(
                    store_root,
                    env,
                    work_walkthrough=args.work_walkthrough,
                    blueprints=args.blueprints,
                )
            else:
                seed(store_root, env)
            if args.blueprints:
                seed_runs(store_root, now)
        write_fake_gh(bin_dir, now)
        server = subprocess.Popen(
            [
                sys.executable,
                __file__,
                "--serve-seeded",
                "--port",
                str(port),
                *(["--fixed-clock"] if args.fixed_clock else []),
            ],
            cwd=store_root,
            env={**env, "PATH": os.pathsep.join([str(bin_dir), env.get("PATH", "")])},
        )
        print(f"http://127.0.0.1:{port}", flush=True)
        return server.wait()
    finally:
        if server is not None and server.poll() is None:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()
        shutil.rmtree(store_root, ignore_errors=True)
        shutil.rmtree(bin_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
