"""Start, inspect, and cancel detached milestone runs."""

from __future__ import annotations

import math
import os
import signal
import time
import uuid
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents.milestone_runs import DRIVER_LOCK, WORKER_LOCK
from orchestra.stage.deliver import job, milestone
from orchestra.stage.deliver.milestone_schedule import parallel_limit
from orchestra.stage.deliver.routing import NO_FLAGS, RunnerFlags
from orchestra.tools import CliTool, pinned_code


@dataclass(frozen=True)
class Request:
    slug: str
    repo: Path
    cwd: Path
    store_root: Path
    store: Path | None
    flags: RunnerFlags
    parallel: int = 1


def _text(raw: JsonObject, key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str):
        raise ValueError(f"invalid {key} in request.json")
    return value


def _runners(value: JsonValue) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError("invalid runner list in request.json")
    return tuple(item for item in value if isinstance(item, str))


def request(directory: Path) -> Request:
    raw = job.read_json_object(directory / "request.json")
    if raw is None:
        raise ValueError(f"missing request.json in {directory}")
    runner = raw.get("runner")
    store = raw.get("store")
    if (runner is not None and not isinstance(runner, str)) or (
        store is not None and not isinstance(store, str)
    ):
        raise ValueError("invalid runner or store in request.json")
    return Request(
        _text(raw, "slug"),
        Path(_text(raw, "repo")),
        Path(_text(raw, "cwd")),
        Path(_text(raw, "store_root")),
        Path(store) if store is not None else None,
        RunnerFlags(_runners(raw.get("prefer")), _runners(raw.get("exclude")), runner),
        parallel_limit(raw.get("parallel", 1)),
    )


def _acquire(directory: Path, slug: str) -> int:
    return job.open_nonblocking_lock(
        directory / DRIVER_LOCK, f"a milestone run is already active for {slug!r}"
    )


def _launch(repo: Path, directory: Path, run_dir: Path, driver_fd: int) -> job.StartedDeliver:
    ready_path = run_dir / "ready.json"
    ready_path.unlink(missing_ok=True)
    worker_fd = job.open_nonblocking_lock(run_dir / WORKER_LOCK, "milestone worker is active")
    worker_log = run_dir / "worker.log"
    code = run_dir / "code"
    try:
        with worker_log.open("ab") as log:
            process = CliTool(repo).start_process(
                pinned_code.module_argv(
                    code,
                    "orchestra.stage.deliver.milestone_worker",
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
            job.stop_worker(process, run_dir / WORKER_LOCK)
            raise RuntimeError(f"milestone worker failed to start; see {worker_log}")
        time.sleep(0.02)
    ready = job.read_json_object(ready_path)
    pid = ready.get("worker_pid") if ready is not None else None
    if not isinstance(pid, int):
        job.stop_worker(process, run_dir / WORKER_LOCK)
        raise RuntimeError(f"milestone worker wrote no pid to {ready_path}")
    return job.StartedDeliver(run_dir.name, pid, directory / "run.log", worker_log)


def start(
    workspace: Workspace,
    cwd: Path,
    repo: Path,
    slug: str,
    *,
    flags: RunnerFlags = NO_FLAGS,
    parallel: int = 1,
) -> job.StartedDeliver:
    if flags.runner is not None and (flags.prefer or flags.exclude):
        raise ValueError("--runner cannot be used with --prefer or --exclude")
    parallel_limit(parallel)
    milestone.validate_start(workspace, slug)
    directory = milestone.directory(repo, slug)
    driver_fd = _acquire(directory, slug)
    try:
        run_id = uuid.uuid4().hex
        run_dir = job.runs_dir(directory) / run_id
        run_dir.mkdir(parents=True)
        pinned_code.export(repo, run_dir / "code")
        job.write_json(
            run_dir / "request.json",
            {
                "slug": slug,
                "repo": str(repo.resolve()),
                "cwd": str(cwd.resolve()),
                "store_root": str(workspace.root),
                "store": str(workspace.store) if workspace.store else None,
                "prefer": list(flags.prefer),
                "exclude": list(flags.exclude),
                "runner": flags.runner,
                "parallel": parallel,
            },
        )
        milestone.reset_attempts(directory, user_start=True)
        job.write_json(directory / "latest.json", {"run_id": run_id})
        return _launch(repo, directory, run_dir, driver_fd)
    finally:
        os.close(driver_fd)


@contextmanager
def foreground_run(repo: Path, slug: str) -> Generator[Path]:
    directory = milestone.directory(repo, slug)
    fd = _acquire(directory, slug)
    try:
        run_id = uuid.uuid4().hex
        run_dir = job.runs_dir(directory) / run_id
        run_dir.mkdir(parents=True)
        milestone.reset_attempts(directory, user_start=True)
        job.write_json(directory / "latest.json", {"run_id": run_id})
        yield run_dir
    finally:
        os.close(fd)


def run_foreground(
    repo: Path, slug: str, action: Callable[[], milestone.MilestoneResult]
) -> tuple[milestone.MilestoneResult, JsonObject]:
    started = time.monotonic()
    with foreground_run(repo, slug) as run_dir:
        result = action()
        response = result.to_json(run_dir.name, time.monotonic() - started)
        job.write_json(run_dir / "result.json", response)
        return result, response


def _restart(repo: Path, slug: str, directory: Path, run_dir: Path) -> None:
    try:
        driver_fd = _acquire(directory, slug)
    # nosemgrep: orchestra.fail-loud-except -- a live driver holds the lock, so no restart
    except job.ActiveDeliver:
        return
    try:
        latest = job.resolve_run_id(directory, slug, None)
        if latest != run_dir.name or (run_dir / "result.json").is_file():
            return
        persisted = milestone.state(directory)
        found = persisted.get("restarts", 0)
        restarts = found if type(found) is int else 0
        if restarts >= 2:
            ready = job.read_json_object(run_dir / "ready.json")
            started = ready.get("started_at") if ready is not None else None
            duration = time.time() - started if isinstance(started, (int, float)) else 0.0
            result = milestone.MilestoneResult(
                "stopped", "crash-limit", slug, "milestone worker crashed three times"
            )
            job.write_json(run_dir / "result.json", result.to_json(run_dir.name, duration))
            milestone.reset_attempts(directory)
            return
        persisted["restarts"] = restarts + 1
        job.write_json(directory / "state.json", persisted)
        _launch(repo, directory, run_dir, driver_fd)
    finally:
        os.close(driver_fd)


def poll(repo: Path, slug: str, *, wait_s: float = 0.0) -> JsonObject:
    if not math.isfinite(wait_s) or wait_s < 0:
        raise ValueError("--wait must be a non-negative finite number")
    directory = milestone.directory(repo, slug)
    run_id = job.resolve_run_id(directory, slug, None)
    run_dir = job.runs_dir(directory) / run_id
    deadline = time.monotonic() + wait_s
    while True:
        result = job.read_json_object(run_dir / "result.json")
        if result is not None:
            return {"state": job.DONE, **result}
        latest = job.resolve_run_id(directory, slug, None) == run_id
        running = job.lock_held(run_dir / WORKER_LOCK) or (
            latest and job.lock_held(directory / DRIVER_LOCK)
        )
        if not running:
            if (run_dir / "result.json").is_file():
                continue
            if not latest or wait_s == 0 or not (run_dir / "request.json").is_file():
                return {"state": job.DONE, "run_id": run_id, "reason": "crashed", "exit_code": 2}
            if time.monotonic() < deadline:
                _restart(repo, slug, directory, run_dir)
                continue
            return {"state": job.DONE, "run_id": run_id, "reason": "crashed", "exit_code": 2}
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return {"state": job.RUNNING, "run_id": run_id, "exit_code": 3}
        time.sleep(min(0.1, remaining))


def cancel(repo: Path, slug: str) -> JsonObject:
    directory = milestone.directory(repo, slug)
    run_id = job.resolve_run_id(directory, slug, None)
    run_dir = job.runs_dir(directory) / run_id
    if not job.lock_held(run_dir / WORKER_LOCK):
        return {"state": "completed", "run_id": run_id, "exit_code": 2}
    ready = job.read_json_object(run_dir / "ready.json")
    pid = ready.get("worker_pid") if ready is not None else None
    if not isinstance(pid, int) or pid <= 0:
        raise RuntimeError(f"milestone run {run_id} has no worker pid")
    try:
        os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError:
        return {"state": "completed", "run_id": run_id, "exit_code": 2}
    return {"state": "requested", "run_id": run_id, "exit_code": 2}
