from __future__ import annotations

import base64
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Protocol

from PIL import Image

from dashboard.dev.errors import DashboardDevError
from dashboard.dev.live import write_milestone_lock
from dashboard.dev.store import store_path
from orchestra.canon.backend import open_backend
from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.canon.sync import init_store
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.workspace import Access, Workspace
from orchestra.composer import idea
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
from orchestra.score.planning.artifact_records import publish
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.tools.git import Git

REPO_ROOT = Path(__file__).resolve().parents[2]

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
DELIVERY_EFFORT = "e2e-delivery"
DELIVERY_MILESTONE = "checkout-rebuild"
PLANNED_MILESTONE = "saved-carts"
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


def check_git(result_code: int, stdout: str, stderr: str) -> None:
    if result_code != 0:
        raise DashboardDevError((stdout + stderr).strip() or "git command failed")


def init_git_repo(store_root: Path, env: dict[str, str] | None = None) -> Git:
    git = Git(store_root, env=env)
    for args in (
        ("init", "-q"),
        ("config", "user.email", "e2e@example.com"),
        ("config", "user.name", "e2e"),
        ("commit", "--allow-empty", "-qm", "init"),
    ):
        result = git.run(*args)
        check_git(result.returncode, result.stdout, result.stderr)
    return git


def init_fixture_store(store_root: Path) -> None:
    init_store(open_backend(store_path(store_root)), ["score", "conductor", "tuner", "composer"])


def seed(
    store_root: Path,
    env: dict[str, str],
    *,
    work_walkthrough: bool = False,
    blueprints: bool = False,
) -> None:
    git = init_git_repo(store_root, env)
    init_fixture_store(store_root)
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
            raise DashboardDevError(f"Missing {record_type} fixture {subject}")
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
        seed_review_tour(store_root)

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
        seed_ideas(project, BP_MILESTONE if blueprints else None)

    seed_visual_report(project, store_root)


IDEA_READY = "record-which-host-and-session-wrote-each-record"
IDEA_UNASSIGNED = "show-task-details-when-you-hover-the-task-graph"
IDEA_RESEARCH = "did-the-fail-loud-milestone-reduce-review-findings"
IDEA_ROUGH = "idea-priority-and-trigger"
IDEA_PROMOTED = "show-where-task-time-goes-outside-the-agent-job"
IDEA_MILESTONE = "plan-the-whole-milestone-in-one-place"
IDEA_PHASE_OF_MILESTONE = "write-the-outcomes-before-the-phase-ends"
IDEA_ANSWERED = "do-check-runs-need-a-write-budget"
IDEA_DISMISSED = "drop-the-old-walkthrough-recorder"
IDEA_PINNED = "keep-the-pinned-research-with-the-question"
IDEA_EFFORT = "file-the-effort-idea-under-its-area"
IDEA_UNTITLED = "idea-without-a-title-line"
AREA_OTHER = "e2e-other"


def seed_ideas(project: Project, milestone: str | None) -> None:
    """One idea in each stage of the Ideas screen, with research that has a newer revision."""
    notes = publish(
        project,
        "session-attribution",
        Path("session-attribution.md"),
        b"# Session attribution\n\nFirst findings.\n",
        title="Session attribution across hosts",
    )
    publish(
        project,
        "session-attribution",
        Path("session-attribution.md"),
        b"# Session attribution\n\nSecond findings.\n",
        title="Session attribution across hosts",
        supersedes=notes["id"],
    )
    volume = publish(
        project,
        "check-run-volume",
        Path("check-run-volume.md"),
        b"# Check-run volume\n\nFew repeat.\n",
        title="Check-run volume per revision",
    )
    idea.open_idea(
        project,
        "Record which host and session wrote each record",
        area=AREA,
        problem="Historical records are tied to a session only by overlapping times.",
        success="Each store write names its host, session and workflow revision.",
        question="Which hosts write the records today?",
    )
    idea.research(project, IDEA_READY, [notes["id"]])
    idea.open_idea(
        project,
        "Show task details when you hover the task graph",
        problem="The task graph shows titles only.",
        success="Hover or keyboard focus shows the details of a task.",
    )
    idea.open_idea(
        project,
        "Did the fail-loud milestone reduce review findings?",
        area=AREA,
        problem="Review found 294 problems on PRs 47 to 127. Nobody has measured it since.",
        question="Are there fewer findings per pull request now, and which kinds remain?",
    )
    idea.open_idea(
        project,
        "Idea priority and trigger",
        area=AREA,
        problem="The list of open ideas can outgrow one triage session.",
    )
    idea.open_idea(
        project,
        "Show where task time goes outside the agent job",
        area=AREA,
        problem="No record explains the 173 s between dispatch and evidence.",
        success="Each report splits that time into queue, setup and checks.",
    )
    idea.promote(project, IDEA_PROMOTED, phase=DONE_PHASE)
    if milestone is not None:
        idea.open_idea(
            project,
            "Plan the whole milestone in one place",
            area=AREA,
            problem="Each phase of the milestone repeats the same context.",
            success="The milestone page holds the context once.",
        )
        idea.promote(project, IDEA_MILESTONE, milestone=milestone)
        idea.open_idea(
            project,
            "Write the outcomes before the phase ends",
            area=AREA,
            problem="A phase ends without its outcome text.",
            success="Each finished phase has its outcome written.",
        )
        idea.promote(project, IDEA_PHASE_OF_MILESTONE, phase=BP_OLD)
    idea.open_idea(
        project,
        "Do check-runs need a write budget?",
        area=AREA,
        problem="Each delivery writes many check-runs.",
        success="The write budget is settled.",
        question="How many check-runs repeat the same evidence for the same revision?",
    )
    idea.research(project, IDEA_ANSWERED, [volume["id"]])
    idea.answer(
        project, IDEA_ANSWERED, "Few check-runs repeat, so a write budget is not worth building."
    )
    idea.open_idea(
        project,
        "Drop the old walkthrough recorder",
        area=AREA,
        problem="The old recorder is no longer used.",
        success="The recorder is gone.",
    )
    idea.dismiss(project, IDEA_DISMISSED, "obsolete")
    project.create(
        record_type="composer:area",
        subject=AREA_OTHER,
        payload={"title": "Other area", "icon": "compass"},
        body="## Scope\n\nA second area for the idea forms.\n",
    )
    idea.open_idea(
        project,
        "Keep the pinned research with the question",
        area=AREA,
        labels=["docs"],
        problem="A later edit could detach the question from its notes.",
        success="The pins, labels and extra body stay after a save.",
        question="Which notes answer this question?",
        body="## Notes\n\nKeep this extra section.\n",
    )
    idea.research(project, IDEA_PINNED, [notes["id"]])
    idea.open_idea(
        project,
        "File the effort idea under its area",
        effort=EFFORT,
        problem="The idea has an effort and no area of its own.",
        success="The area menu starts at the area of the effort.",
    )
    project.create(
        record_type="composer:idea",
        subject=IDEA_UNTITLED,
        payload={"status": "open", "area": AREA},
        body="An idea whose body has no title line.\n\n## Problem\n\nThe first line is not a heading.\n",
    )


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
RUNNER_MODELS = {"sonnet": "claude-sonnet-5-5", "sol": "gpt-5.5", "grok": "grok-4.7"}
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
                    model=RUNNER_MODELS[runner],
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
REVIEW_STATES = (
    "ready",
    "running",
    "auto",
    "blocked",
    "merged",
    "noui",
    "single-demo",
    "tour",
    "tour-unavailable",
    "refused",
    "unchecked",
)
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


REVIEW_TOUR_SCENARIOS = (
    ("show-review", "The Review tab leads with the scenario tour.", "review"),
    ("refuse-stale-merge", "The Review tab refuses a stale merge.", "refusal"),
)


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


def seed_review_tour(store_root: Path) -> None:
    directory = phase_deliver_dir(store_root, REVIEW_PHASE) / "tour" / REVIEW_HEAD
    directory.mkdir(parents=True)
    (directory / "tour.ts").write_text("// Fixture tour script.\n", encoding="utf-8")
    scenarios: list[JsonValue] = []
    for identifier, sentence, image_name in REVIEW_TOUR_SCENARIOS:
        clip = f"{identifier}.webm"
        (directory / clip).write_bytes(_WALKTHROUGH_WEBM)
        images: list[JsonValue] = []
        for width, size in REVIEW_WIDTHS.items():
            before = f"{identifier}-{image_name}-{width}-before.png"
            after = f"{identifier}-{image_name}-{width}.png"
            Image.new("RGB", size, "navy").save(directory / before)
            Image.new("RGB", size, "teal").save(directory / after)
            images.append(
                {
                    "name": image_name,
                    "width": int(width),
                    "before": before,
                    "after": after,
                }
            )
        scenarios.append(
            {
                "id": identifier,
                "sentence": sentence,
                "new": False,
                "result": "passed",
                "error": None,
                "screenshot": None,
                "clip": clip,
                "before_error": None,
                "images": images,
            }
        )
    manifest: JsonObject = {
        "revision": REVIEW_HEAD,
        "base": "b" * 40,
        "digest": "e2e-tour",
        "script": "tour.ts",
        "scenarios": scenarios,
    }
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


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
            raise DashboardDevError((result.stdout + result.stderr).strip() or "git command failed")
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
    git(store_root, "add", "-f", "design", "orchestra.toml")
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
        effort: str = BP_EFFORT,
    ) -> None:
        payload: JsonObject = {"title": title, "ordinal": ordinal, "effort": effort}
        if milestone:
            payload["milestone"] = milestone
        if depends_on:
            payload["depends_on"] = list(depends_on)
        create("score:phase", subject, payload, body=body)
        transition("score:phase", subject, *states)

    def blueprint(
        subject: str, artifacts: list[str], plan: str = PLAN_TEXT, effort: str = BP_EFFORT
    ) -> None:
        body = blueprint_body(plan)
        create(
            "score:blueprint",
            subject,
            {
                "phase": subject,
                "effort": effort,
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
        effort: str = BP_EFFORT,
    ) -> None:
        payload: JsonObject = {
            "title": f"Work {subject}",
            "phase": phase_subject,
            "kind": "deliver",
            "assignee": "agent",
            "effort": effort,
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

    create(
        "score:effort", DELIVERY_EFFORT, {"goal": "Rebuild the shop checkout", "kind": "deliver"}
    )
    for ordinal, slug, title, goal in (
        (1, DELIVERY_MILESTONE, "Checkout rebuild", "A buyer pays on one short page."),
        (2, PLANNED_MILESTONE, "Saved carts", "A buyer returns and finds the same cart."),
    ):
        create(
            "score:milestone",
            slug,
            {"title": title, "ordinal": ordinal, "effort": DELIVERY_EFFORT},
            body=f"## Goal\n\n{goal}\n\n## Exit criteria\n\n- The shop tests pass.",
        )

    def delivery_phase(
        subject: str, title: str, ordinal: int, milestone: str, *states: str
    ) -> None:
        phase(
            subject,
            title,
            ordinal,
            sections,
            *states,
            milestone=milestone,
            effort=DELIVERY_EFFORT,
        )

    delivery_phase("cart-totals", "Cart totals", 1, DELIVERY_MILESTONE, "in_progress", "done")
    delivery_phase("payment-step", "Payment step", 2, DELIVERY_MILESTONE, "in_progress")
    blueprint("payment-step", [], effort=DELIVERY_EFFORT)
    work_item("payment-step-1", "payment-step", "R1", "in_progress", "done", effort=DELIVERY_EFFORT)
    work_item("payment-step-2", "payment-step", "R2", "in_progress", effort=DELIVERY_EFFORT)
    delivery_phase("order-receipt", "Order receipt", 3, DELIVERY_MILESTONE)
    delivery_phase("store-the-cart", "Store the cart", 4, PLANNED_MILESTONE)
    blueprint("store-the-cart", [], effort=DELIVERY_EFFORT)
    delivery_phase("restore-the-cart", "Restore the cart", 5, PLANNED_MILESTONE)
    write_milestone_lock(store_root, DELIVERY_MILESTONE)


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


KNOWN_SEEDS = ("demo", "empty")


def validate_seed(seed: str) -> str:
    if seed not in KNOWN_SEEDS:
        raise DashboardDevError(f"unknown seed: {seed}")
    return seed


def seed_empty(store_root: Path, env: dict[str, str] | None = None) -> None:
    init_git_repo(store_root, env)
    init_fixture_store(store_root)


def seed_demo(
    store_root: Path, env: dict[str, str] | None = None, *, now: datetime | None = None
) -> None:
    seed(store_root, env or dict(os.environ), work_walkthrough=True, blueprints=True)
    seed_runs(store_root, now or datetime.now(UTC))


FIXTURE_DEV_POLICY = """
[dev]
idle_timeout = 1800
seed = "demo"
preview = "web"

[dev.services.web]
argv = ["python3", "fixture_preview.py"]
cwd = "."
depends_on = []
readiness = "tcp"
"""

FIXTURE_PREVIEW = """\
import os
import sys
from pathlib import Path

HOST = os.environ["ORCHESTRA_DEV_HOST"]
PORT = int(os.environ["ORCHESTRA_DEV_PORT"])
WORKTREE = Path(os.environ["ORCHESTRA_DEV_WORKTREE"])
DATA = Path(os.environ["ORCHESTRA_DEV_DATA"])
REPO_ROOT = Path(__REPO_ROOT__)

if (WORKTREE / ".fail-setup").exists():
    raise SystemExit("API setup failed. The database migration could not run.")

DATA.mkdir(parents=True, exist_ok=True)
marker = DATA / "identity.txt"
if not marker.exists():
    marker.write_text(WORKTREE.name, encoding="utf-8")

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import uvicorn
from fastapi import FastAPI
from fastapi.responses import PlainTextResponse

from dashboard.dev.app import create_fixture_app, install_fakes
from orchestra.canon.workspace import Access, Workspace
from orchestra.tools.git import Git

primary = Git(WORKTREE).primary_checkout()
project = Workspace.resolve(primary, access=Access.READ).open()
install_fakes()
dashboard = create_fixture_app(project, environment_controls=False)
app = FastAPI()


@app.get("/")
def preview_root() -> PlainTextResponse:
    identity = marker.read_text(encoding="utf-8")
    return PlainTextResponse(f"phase preview {WORKTREE.name} {identity}")


app.mount("/", dashboard)
uvicorn.run(app, host=HOST, port=PORT, proxy_headers=False, log_level="warning")
"""


def fixture_dev_policy() -> str:
    """Return fixture [dev] policy that launches the preview with this interpreter."""
    return FIXTURE_DEV_POLICY.replace(
        'argv = ["python3", "fixture_preview.py"]',
        f'argv = ["{sys.executable}", "fixture_preview.py"]',
    )


def install_fixture_preview(store_root: Path) -> None:
    """Write the fixture preview into the primary checkout and each worktree."""
    preview = FIXTURE_PREVIEW.replace("__REPO_ROOT__", repr(str(REPO_ROOT)))
    (store_root / "fixture_preview.py").write_text(preview, encoding="utf-8")
    trees = store_root / ".worktrees"
    if trees.is_dir():
        for path in trees.iterdir():
            if path.is_dir():
                (path / "fixture_preview.py").write_text(preview, encoding="utf-8")


def commit_fixture_dev_policy(store_root: Path, env: dict[str, str] | None = None) -> None:
    """Commit trusted [dev] policy so discovery can bind fixture worktrees."""
    path = store_root / "orchestra.toml"
    text = path.read_text(encoding="utf-8") if path.is_file() else POLICY
    if "[dev]" not in text:
        path.write_text(text.rstrip() + "\n" + fixture_dev_policy(), encoding="utf-8")
    install_fixture_preview(store_root)
    git = Git(store_root, env=env)
    git.text("add", "orchestra.toml", "fixture_preview.py")
    status = git.run("diff", "--cached", "--quiet")
    if status.returncode != 0:
        git.text("commit", "-qm", "fixture dev policy")
    install_fixture_preview(store_root)


def apply_seed(store_root: Path, seed_name: str, env: dict[str, str] | None = None) -> None:
    validate_seed(seed_name)
    values = env or dict(os.environ)
    if seed_name == "empty":
        seed_empty(store_root, env)
    else:
        seed_demo(store_root, env)
    if values.get("ORCHESTRA_DEV_FIXTURE_DEV_POLICY") == "1":
        commit_fixture_dev_policy(store_root, values)
