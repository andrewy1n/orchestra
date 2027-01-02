"""Start, restart, inspect and cancel the detached queue worker."""

from __future__ import annotations

import math
import os
import re
import signal
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from orchestra.canon.types import JsonObject
from orchestra.canon.workspace import Workspace
from orchestra.stage.deliver import job, milestone, milestone_job, queue_run, queue_store
from orchestra.stage.deliver.routing import NO_FLAGS, RunnerFlags
from orchestra.tools import CliTool, pinned_code

_DRIVER = "driver.lock"
_WORKER = "worker.lock"


@dataclass(frozen=True)
class Request:
    repo: Path
    cwd: Path
    workspace: Workspace
    flags: RunnerFlags
    until: float
    parallel: int = 1


def request(run_dir: Path) -> Request:
    raw = job.read_json_object(run_dir / "request.json")
    if raw is None:
        raise ValueError(f"missing request.json in {run_dir}")
    until = raw.get("until")
    if (
        type(until) not in (int, float)
        or not isinstance(until, (int, float))
        or not math.isfinite(until)
    ):
        raise ValueError("invalid until in request.json")
    values = milestone_job.request(run_dir)
    return Request(
        values.repo,
        values.cwd,
        Workspace(values.store_root, store=values.store),
        values.flags,
        until,
        queue_run.parallel_limit(raw.get("parallel", 1)),
    )


def stop_time(value: str, now: float) -> float:
    if re.fullmatch(r"[0-9]{2}:[0-9]{2}", value):
        hour, minute = map(int, value.split(":"))
        today = datetime.fromtimestamp(now).replace(
            hour=hour, minute=minute, second=0, microsecond=0
        )
        end = today.timestamp()
        if end <= now:
            end = (today + timedelta(days=1)).timestamp()
    else:
        parsed = datetime.fromisoformat(value)
        if parsed.utcoffset() is None:
            raise ValueError("--until requires an ISO 8601 offset or HH:MM")
        end = parsed.timestamp()
    if end <= now:
        raise ValueError("--until must be in the future")
    return end


def _acquire(root: Path) -> int:
    return job.open_nonblocking_lock(root / _DRIVER, "a queue worker is already active")


def _launch(repo: Path, run_dir: Path, driver_fd: int) -> job.StartedDeliver:
    ready_path = run_dir / "ready.json"
    ready_path.unlink(missing_ok=True)
    worker_fd = job.open_nonblocking_lock(run_dir / _WORKER, "queue worker is active")
    log_path = run_dir / "worker.log"
    code = run_dir / "code"
    try:
        with log_path.open("ab") as log:
            process = CliTool(repo).start_process(
                pinned_code.module_argv(
                    code,
                    "orchestra.stage.deliver.queue_worker",
                    [str(run_dir), str(driver_fd), str(worker_fd)],
                ),
                cwd=repo,
                env=pinned_code.with_pin(code),
                stdout=log,
                pass_fds=(driver_fd, worker_fd),
            )
    finally:
        os.close(worker_fd)
    deadline = time.monotonic() + job.READY_TIMEOUT_SECONDS
    while not ready_path.is_file():
        if process.returncode is not None or time.monotonic() >= deadline:
            job.stop_worker(process, run_dir / _WORKER)
            raise RuntimeError(f"queue worker failed to start; see {log_path}")
        time.sleep(0.02)
    ready = job.read_json_object(ready_path)
    pid = ready.get("worker_pid") if ready is not None else None
    if type(pid) is not int:
        job.stop_worker(process, run_dir / _WORKER)
        raise RuntimeError(f"queue worker wrote no pid to {ready_path}")
    return job.StartedDeliver(run_dir.name, pid, log_path, log_path)


def start(
    workspace: Workspace,
    cwd: Path,
    repo: Path,
    until: str,
    *,
    flags: RunnerFlags = NO_FLAGS,
    parallel: int = 1,
) -> job.StartedDeliver:
    queue_run.parallel_limit(parallel)
    if flags.runner is not None and (flags.prefer or flags.exclude):
        raise ValueError("--runner cannot be used with --prefer or --exclude")
    end = stop_time(until, time.time())
    root = queue_store.directory(repo)
    driver_fd = _acquire(root)
    try:
        if not any(item["status"] in ("pending", "running") for item in queue_store.items(root)):
            raise ValueError("the queue has no pending items")
        run_dir = job.runs_dir(root) / uuid.uuid4().hex
        run_dir.mkdir(parents=True)
        pinned_code.export(repo, run_dir / "code")
        job.write_json(
            run_dir / "request.json",
            {
                "slug": "queue",
                "repo": str(repo.resolve()),
                "cwd": str(cwd.resolve()),
                "store_root": str(workspace.root),
                "store": str(workspace.store) if workspace.store else None,
                "prefer": list(flags.prefer),
                "exclude": list(flags.exclude),
                "runner": flags.runner,
                "until": end,
                "parallel": parallel,
            },
        )
        queue_run.reset_restarts(root)
        job.write_json(root / "latest.json", {"run_id": run_dir.name})
        return _launch(repo, run_dir, driver_fd)
    finally:
        os.close(driver_fd)


def _restart(repo: Path, root: Path, run_dir: Path) -> None:
    try:
        driver_fd = _acquire(root)
    # nosemgrep: orchestra.fail-loud-except -- a live driver holds the lock, so no restart
    except job.ActiveDeliver:
        return
    try:
        if (
            job.resolve_run_id(root, "queue", None) != run_dir.name
            or (run_dir / "result.json").is_file()
        ):
            return
        state = milestone.state(root)
        count = state.get("restarts", 0)
        if type(count) is not int:
            raise ValueError("invalid queue restart count")
        completion = queue_store.state(root).finished
        if state.get("completion") != completion:
            count = 0
        if count >= 2:
            queue_run.recover(root, run_dir.name, time.time())
            values = request(run_dir)
            queue_run.finalize(
                root,
                run_dir,
                values.until,
                time.time(),
                "crash-limit",
                "The queue worker crashed three consecutive times.",
                parallel=values.parallel,
            )
            return
        job.write_json(root / "state.json", {"restarts": count + 1, "completion": completion})
        _launch(repo, run_dir, driver_fd)
    finally:
        os.close(driver_fd)


def poll(repo: Path, *, wait_s: float = 0.0) -> JsonObject:
    if not math.isfinite(wait_s) or wait_s < 0:
        raise ValueError("--wait must be a non-negative finite number")
    root = queue_store.directory(repo)
    run_id = job.resolve_run_id(root, "queue", None)
    run_dir = job.runs_dir(root) / run_id
    deadline = time.monotonic() + wait_s
    while True:
        result = job.read_json_object(run_dir / "result.json")
        if result is not None:
            return {"state": job.DONE, **result}
        latest = job.resolve_run_id(root, "queue", None) == run_id
        running = job.lock_held(run_dir / _WORKER) or (latest and job.lock_held(root / _DRIVER))
        if not running:
            if (run_dir / "result.json").is_file():
                continue
            if not latest:
                return {
                    "state": job.DONE,
                    "run_id": run_id,
                    "reason": "crash-limit",
                    "exit_code": 2,
                }
            _restart(repo, root, run_dir)
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {"state": job.RUNNING, "run_id": run_id, "exit_code": 3}
        time.sleep(min(0.1, remaining))


def cancel(repo: Path) -> JsonObject:
    root = queue_store.directory(repo)
    run_id = job.resolve_run_id(root, "queue", None)
    run_dir = job.runs_dir(root) / run_id
    if (run_dir / "result.json").is_file() or not job.lock_held(run_dir / _WORKER):
        return {"state": "completed", "run_id": run_id, "exit_code": 2}
    ready = job.read_json_object(run_dir / "ready.json")
    pid = ready.get("worker_pid") if ready is not None else None
    if type(pid) is not int or pid <= 0:
        raise RuntimeError(f"queue run {run_id} has no worker pid")
    try:
        os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError:
        return {"state": "completed", "run_id": run_id, "exit_code": 2}
    return {"state": "requested", "run_id": run_id, "exit_code": 2}
