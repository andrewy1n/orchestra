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
from datetime import datetime, timedelta, timezone, tzinfo
from io import BytesIO
from itertools import count
from pathlib import Path
from typing import Protocol
from unittest.mock import patch

import uvicorn
from fastapi import HTTPException
from PIL import Image

from dashboard.backend.server.app import create_app
from dashboard.backend.server.pull_requests import PullRequestCache
from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.canon.types import JsonObject
from orchestra.canon.workspace import Access, Workspace
from orchestra.conductor.landing.visual_report import (
    build_visual_report,
    report_subject,
    report_title,
)
from orchestra.conductor.verification.review.visual_evidence import ImagePair, VisualEvidence
from orchestra.score.planning.artifact_records import current_artifacts, publish
from orchestra.score.planning.blueprint import compute_contract_sha256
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


SEEDED_AT = datetime(2026, 1, 5, 12, tzinfo=timezone.utc)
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

    create("composer:area", AREA, {"title": "E2E area"}, AREA_SECTIONS)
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
            "claim": "E2E journal entry",
            "basis": "The journal lists a live finding.",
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

    seed_visual_report(project, store_root)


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


def seed_visual_report(project: Project, store_root: Path) -> None:
    revision = Git(store_root).head()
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


def serve_seeded(port: int, fixed_clock: bool) -> None:
    if fixed_clock:
        for module in ("dashboard.backend.server.service", "orchestra.views.read.snapshot"):
            patch(f"{module}.datetime", FixedDatetime).start()
    target = Workspace.resolve(Path.cwd(), access=Access.WRITE).open()
    app = create_app(target, PullRequestCache(target.project_root).current)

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
    app.router.routes.insert(0, app.router.routes.pop())
    uvicorn.run(app, host="127.0.0.1", port=port)


def pull_request_row(
    number: int, branch: str, *, state: str = "OPEN", draft: bool = False
) -> dict[str, object]:
    return {
        "number": number,
        "state": state,
        "isDraft": draft,
        "mergedAt": "2026-01-02T03:04:05Z" if state == "MERGED" else None,
        "url": f"{PR_URL}{number}",
        "headRefName": branch,
        "headRefOid": "abc",
        "isCrossRepository": False,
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


def write_fake_gh(bin_dir: Path) -> None:
    script = bin_dir / "gh"
    script.write_text(GH_SCRIPT, encoding="utf-8")
    script.chmod(0o755)
    rows = [
        pull_request_row(11, f"phase/{BP_DONE}", state="MERGED"),
        pull_request_row(12, f"phase/{BP_DRAFT}", draft=True),
        pull_request_row(14, f"phase/{BP_MERGED}", state="MERGED"),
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
        write_fake_gh(bin_dir)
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
