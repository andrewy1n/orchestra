"""Detached entry point for the queue worker."""

from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path
from types import FrameType

from orchestra.stage.deliver import job, queue_job, queue_run
from orchestra.tools import CliTool
from orchestra.views.cli import architecture_context, render_brief


def run(run_dir: Path, driver_fd: int, worker_fd: int) -> int:
    def cancel(signum: int, frame: FrameType | None) -> None:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise KeyboardInterrupt

    try:
        request = queue_job.request(run_dir)
        root = run_dir.parent.parent
        runner = queue_run.Runner(
            request.workspace,
            request.repo,
            request.cwd,
            sys.stderr,
            render_brief,
            architecture_context,
            flags=request.flags,
        )

        def ready() -> None:
            CliTool.share_process_group()
            signal.signal(signal.SIGTERM, cancel)
            job.write_json(
                run_dir / "ready.json", {"worker_pid": os.getpid(), "started_at": time.time()}
            )

        queue_run.run(
            root,
            run_dir,
            request.until,
            runner,
            parallel=request.parallel,
            on_start=ready,
            on_stop=lambda: signal.signal(signal.SIGTERM, signal.SIG_IGN),
        )
    finally:
        os.close(driver_fd)
        os.close(worker_fd)
    return 0


def main() -> int:
    if len(sys.argv) != 4:
        print("expected run directory, driver descriptor and worker descriptor", file=sys.stderr)
        return 2
    return run(Path(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]))


if __name__ == "__main__":
    # Executor shutdown can join an abandoned item's nested threads.
    os._exit(main())
