"""Detached worker entry point for `orchestra deliver milestone`."""

from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path
from types import FrameType

from orchestra.canon.workspace import Workspace
from orchestra.stage.deliver import job, milestone, milestone_job
from orchestra.stage.deliver.phase_gate import MilestoneResult
from orchestra.tools import CliTool
from orchestra.views.cli import architecture_context, render_brief


def _stop_jobs() -> None:
    root = os.getpid()
    proc = Path("/proc")
    if os.getpgrp() != root or not proc.is_dir():
        return
    for entry in proc.iterdir():
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        if pid == root:
            continue
        try:
            if os.getpgid(pid) == root:
                os.kill(pid, signal.SIGKILL)
        # nosemgrep: orchestra.fail-loud-except -- a job process that exited before the worker stops it is already gone
        except OSError:
            continue


def run(run_dir: Path, driver_fd: int, worker_fd: int) -> int:
    request = milestone_job.request(run_dir)
    started = time.monotonic()

    def cancel(signum: int, frame: FrameType | None) -> None:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise KeyboardInterrupt

    try:
        CliTool.share_process_group()
        signal.signal(signal.SIGTERM, cancel)
        job.write_json(
            run_dir / "ready.json",
            {
                "worker_pid": os.getpid(),
                "started_at": time.time(),
            },
        )
        workspace = Workspace(request.store_root, store=request.store)
        try:
            result = milestone.run(
                workspace,
                request.repo,
                request.slug,
                cwd=request.cwd,
                stream=sys.stderr,
                render_brief=render_brief,
                architecture_context=architecture_context,
                flags=request.flags,
                parallel=request.parallel,
            )
        except KeyboardInterrupt:
            result = MilestoneResult(
                "stopped", "cancelled", request.slug, "The worker received a cancel signal."
            )
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        _stop_jobs()
        job.write_json(
            run_dir / "result.json", result.to_json(run_dir.name, time.monotonic() - started)
        )
    finally:
        _stop_jobs()
        os.close(driver_fd)
        os.close(worker_fd)
    return 0


def main() -> int:
    if len(sys.argv) != 4:
        print("expected run directory, driver descriptor and worker descriptor", file=sys.stderr)
        return 2
    return run(Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]))


if __name__ == "__main__":
    # Executor shutdown can join an abandoned phase thread.
    os._exit(main())
