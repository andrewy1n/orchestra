from __future__ import annotations

import argparse
import os
import shutil
import signal
import socket
import sqlite3
import sys
import tempfile
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import uvicorn
from fastapi import HTTPException

from dashboard.dev.app import create_fixture_app, install_fakes
from dashboard.dev.clock import FixedDatetime, seed_clock
from dashboard.dev.fakes import write_fake_gh
from dashboard.dev.live import LiveMode, end_live_run, hold_milestone_runs, seed_live_run
from dashboard.dev.seeds import (
    BP_BUILD,
    CHAIN_PHASE,
    LIVE_SUBJECTS,
    PHASE,
    REPO_ROOT,
    REVIEW_STATE,
    REVIEW_STATES,
    SERVED_AT,
    TASK,
    WIDE_PHASE,
    commit_fixture_dev_policy,
    seed,
    seed_runs,
)
from orchestra.canon.workspace import Access, Workspace
from orchestra.score.planning.artifact_records import current_artifacts, publish
from orchestra.tools.cli_tool import CliTool, ProcessHandle
from orchestra.tools.errors import ToolTimeoutError

SERVE_FILE = Path(__file__).resolve()

__all__ = [
    "CHAIN_PHASE",
    "PHASE",
    "REPO_ROOT",
    "TASK",
    "WIDE_PHASE",
    "main",
    "run",
    "seed",
]


def run(command: list[str], cwd: Path, env: dict[str, str]) -> None:
    result = CliTool(cwd, timeout=None, env=env).capture_group(command)
    if result.returncode != 0:
        sys.stderr.write((result.stdout or "") + (result.stderr or ""))
        raise SystemExit(result.returncode)


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def bind_strict(port: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError as error:
            raise SystemExit(f"cannot bind 127.0.0.1:{port}: {error}") from error


def serve_seeded(port: int, fixed_clock: bool) -> None:
    if fixed_clock:
        for module in ("dashboard.backend.server.service", "orchestra.views.read.snapshot"):
            patch(f"{module}.datetime", FixedDatetime).start()
    target = Workspace.resolve(Path.cwd(), access=Access.WRITE).open()
    # A sandboxed preview cannot create the WAL files that SQLite removes with the last connection.
    connection = sqlite3.connect(target.store_path / "canon.db")
    connection.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchall()
    install_fakes()
    hold_milestone_runs(Path.cwd())
    app = create_fixture_app(target, environment_controls=True)

    @app.post("/__e2e__/review/{subject}")
    def set_review_state(subject: str, state: str) -> dict[str, str]:
        if state == "default":
            REVIEW_STATE.pop(subject, None)
        elif state in REVIEW_STATES:
            REVIEW_STATE[subject] = state
        else:
            raise HTTPException(status_code=404)
        return {"state": state}

    @app.post("/__e2e__/live/{phase}")
    def set_live_run(phase: str, mode: LiveMode | None = None) -> dict[str, str]:
        if phase != BP_BUILD:
            raise HTTPException(status_code=404)
        if mode is None:
            end_live_run(Path.cwd(), phase)
        else:
            seed_live_run(Path.cwd(), phase, SERVED_AT if fixed_clock else datetime.now(UTC), mode)
        return {"mode": mode or "off"}

    @app.post("/__e2e__/environment-setup/{phase}")
    def set_environment_setup(phase: str, fail: str = "0") -> dict[str, str]:
        if not phase.replace("-", "").isalnum():
            raise HTTPException(status_code=404)
        tree = Path.cwd() / ".worktrees" / phase
        if not tree.is_dir():
            raise HTTPException(status_code=404)
        flag = tree / ".fail-setup"
        if fail == "1":
            flag.write_text("fail\n", encoding="utf-8")
        elif flag.exists():
            flag.unlink()
        return {"phase": phase, "fail": fail}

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
    for _ in range(4):
        app.router.routes.insert(0, app.router.routes.pop())
    bind_strict(port)
    uvicorn.run(app, host="127.0.0.1", port=port)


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
    if args.port:
        bind_strict(args.port)
        port = args.port
    else:
        port = free_port()

    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(
            filter(None, [str(REPO_ROOT), os.environ.get("PYTHONPATH", "")])
        ),
    }
    store_root = Path(tempfile.mkdtemp(prefix="dashboard-e2e-"))
    bin_dir = Path(tempfile.mkdtemp(prefix="dashboard-e2e-bin-"))
    state_home = store_root / ".xdg-state"
    state_home.mkdir()
    env["XDG_STATE_HOME"] = str(state_home)
    server: ProcessHandle | None = None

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
            commit_fixture_dev_policy(store_root, env)
        write_fake_gh(bin_dir, now)
        server = CliTool(
            store_root, env={**env, "PATH": os.pathsep.join([str(bin_dir), env.get("PATH", "")])}
        ).start_process(
            [
                sys.executable,
                str(SERVE_FILE),
                "--serve-seeded",
                "--port",
                str(port),
                *(["--fixed-clock"] if args.fixed_clock else []),
            ],
            cwd=store_root,
            env={**env, "PATH": os.pathsep.join([str(bin_dir), env.get("PATH", "")])},
            stdout=None,
            stderr=None,
        )
        print(f"http://127.0.0.1:{port}", flush=True)
        return server.wait()
    finally:
        if server is not None and server.returncode is None:
            server.terminate_group()
            try:
                server.wait(timeout=10)
            except ToolTimeoutError:
                server.kill_group()
        shutil.rmtree(store_root, ignore_errors=True)
        shutil.rmtree(bin_dir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
