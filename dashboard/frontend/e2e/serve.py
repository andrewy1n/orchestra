from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

from orchestra.canon.sections import body_sections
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


def seed(store_root: Path, env: dict[str, str], *, work_walkthrough: bool = False) -> None:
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
    canon = [sys.executable, "-m", "orchestra.canon", "--root", str(store_root)]

    def create(
        record_type: str,
        subject: str,
        payload: dict[str, object],
        sections: tuple[str, ...] = (),
        body: str = "",
    ) -> None:
        command = [
            *canon,
            "create",
            "--type",
            record_type,
            "--subject",
            subject,
            "--payload",
            json.dumps(payload),
        ]
        if sections:
            body = "\n\n".join(f"## {name}\n\nE2E {name}." for name in sections)
        if body:
            command.extend(["--body", body])
        run(command, REPO_ROOT, env)

    run([*canon, "init", "--schemas", "score,conductor,tuner,composer"], REPO_ROOT, env)
    create("composer:area", AREA, {"title": "E2E area"}, AREA_SECTIONS)
    create("score:effort", EFFORT, {"goal": "Exercise the packaged dashboard", "kind": "deliver"})
    create("composer:placement", EFFORT, {"area": AREA})
    phase_body = (
        "\n\n".join(f"## {name}\n\nE2E {name}." for name in PHASE_SECTIONS) + "\n\n" + SPEC_BODY
    )
    create(
        "score:phase",
        PHASE,
        {"title": "E2E phase", "ordinal": 1, "effort": EFFORT, "weight": "light"},
        body=phase_body,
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
        payload: dict[str, object] = {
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
        for state in states:
            run(
                [
                    *canon,
                    "update",
                    "--type",
                    record_type,
                    "--subject",
                    subject,
                    "--transition",
                    state,
                ],
                REPO_ROOT,
                env,
            )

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
        create(
            "composer:idea",
            "work-walkthrough",
            {"status": "open", "kind": "deliver", "area": AREA},
            body="Package the dashboard.",
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Serve the dashboard on a seeded temporary store")
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--work-walkthrough", action="store_true")
    args = parser.parse_args()
    port = args.port or free_port()

    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            filter(None, [str(REPO_ROOT), os.environ.get("PYTHONPATH", "")])
        ),
    }
    store_root = Path(tempfile.mkdtemp(prefix="dashboard-e2e-"))
    server: subprocess.Popen[bytes] | None = None

    def stop(_signum: int, _frame: object) -> None:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        if args.work_walkthrough:
            seed(store_root, env, work_walkthrough=True)
        else:
            seed(store_root, env)
        server = subprocess.Popen(
            [sys.executable, "-m", "dashboard.backend.server", "--port", str(port)],
            cwd=store_root,
            env=env,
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


if __name__ == "__main__":
    sys.exit(main())
