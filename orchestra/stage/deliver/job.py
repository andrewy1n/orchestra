"""Launch, inspect, and stop detached `orchestra deliver` worker processes."""

from __future__ import annotations

import fcntl
import json
import math
import os
import signal
import time
import uuid
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.job import refuse_job_write
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents.telemetry import read_run_state
from orchestra.conductor.landing import gate
from orchestra.conductor.landing.github_pr import github_client
from orchestra.conductor.landing.landing import latest_landing, latest_pull_request, phase_place
from orchestra.conductor.landing.merge_request import (
    MergeRequestError,
    read_merge_request,
    remove_merge_request,
    write_merge_request,
)
from orchestra.conductor.phases.progress.close import pending_close
from orchestra.config.project_config import ProjectConfigError, load_project_config
from orchestra.score.planning.phase import current_phase_model
from orchestra.stage.deliver import preflight
from orchestra.stage.deliver.evidence import post_merge_blockers
from orchestra.stage.deliver.progress import LOG_NAME, log_directory, recent_events
from orchestra.stage.deliver.routing import NO_FLAGS, RunnerFlags
from orchestra.stage.deliver.saved_settings import (
    SavedSettingsError,
    digest_saved,
    load_saved,
    resolve_current,
)
from orchestra.tools import CliTool, Git, ProcessHandle, pinned_code
from orchestra.tools.errors import OrchestraError

READY_TIMEOUT_SECONDS = 10.0
RUNNING = "running"
DONE = "done"
_DRIVER_LOCK = "driver.lock"
_WORKER_LOCK = "worker.lock"
_LATEST_FILE = "latest.json"


@dataclass(frozen=True)
class StartedDeliver:
    run_id: str
    pid: int
    log_path: Path
    worker_log: Path


class AlreadyMerged(OrchestraError, RuntimeError):
    """The pull request of the phase is merged and nothing after the merge is open."""


class ActiveDeliver(OrchestraError, RuntimeError):
    """The phase already has a driver."""


@contextmanager
def merge_handoff(directory: Path) -> Generator[None]:
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "merge-handoff.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def change_merge_request(
    project: Project, repo: Path, phase: str, head: str, *, cancel: bool = False
) -> None:
    refuse_job_write(project.store_path)
    records = project.records()
    current = current_phase_model(phase, records)
    if current is None:
        raise MergeRequestError(f"phase {phase!r} does not exist")
    directory = log_directory(repo, phase)
    with merge_handoff(directory):
        place = phase_place(current, repo)
        if not place.worktree.is_dir():
            raise MergeRequestError(f"phase worktree {place.worktree} is missing")
        requested = read_merge_request(directory)
        landing = latest_pull_request(records, phase)
        if landing is None:
            raise MergeRequestError("the phase has no recorded pull request")
        pull = github_client(place.worktree).pull_request_details(landing.number)
        if pull.state != "OPEN":
            raise MergeRequestError(f"pull request {pull.number} is {pull.state}")
        local = Git(place.worktree).head()
        if head != pull.head_sha or head != local or head != landing.head_sha:
            if (
                not cancel
                and requested is not None
                and (requested != pull.head_sha or requested != local)
            ):
                remove_merge_request(directory, requested)
            raise MergeRequestError(
                f"stale head {head}; pull request head is {pull.head_sha} and worktree head is {local}"
            )
        if cancel:
            remove_merge_request(directory, head, refuse_mismatch=True)
            return
        if pull.is_draft:
            raise MergeRequestError("the pull request is a Draft")
        state = read_run_state(repo, phase)
        latest = latest_landing(records, phase)
        if (
            latest is None
            or not latest.published
            or (state is not None and state.status == "blocked")
        ):
            detail = state.blocker if state is not None else None
            raise MergeRequestError(f"the phase is blocked: {detail or 'the landing is not Ready'}")
        if findings := post_merge_blockers(records):
            raise MergeRequestError(
                "the phase is blocked by post-merge findings: " + ", ".join(findings)
            )
        terms = [
            *gate.gate_terms(project, phase, head_worktree=place.worktree),
            *gate.merge_sign_off_terms(project, phase, head),
        ]
        if missing := gate.missing_terms(terms):
            raise MergeRequestError(
                "the phase is blocked: " + "; ".join(gate.format_missing(missing))
            )
        if load_project_config(place.worktree).merge_evidence_adapter is None:
            raise MergeRequestError("merge_evidence.adapter must be configured")
        write_merge_request(directory, head)


def start_for_merge(
    workspace: Workspace, start_dir: Path, repo: Path, phase: str
) -> StartedDeliver | None:
    deadline = time.monotonic() + READY_TIMEOUT_SECONDS
    directory = log_directory(repo, phase)
    while True:
        with merge_handoff(directory):
            if read_merge_request(directory) is None:
                return None
            state = read_run_state(repo, phase)
            if lock_held(directory / _DRIVER_LOCK):
                if state is None or state.status in ("running", "waiting"):
                    return None
            else:
                try:
                    return start(workspace, start_dir, repo, phase)
                # nosemgrep: orchestra.fail-loud-except -- retried until the deadline, which raises ActiveDeliver
                except ActiveDeliver:
                    pass
        if time.monotonic() >= deadline:
            raise ActiveDeliver(f"the finishing deliver run for {phase!r} did not release its lock")
        time.sleep(0.02)


def write_json(path: Path, value: JsonObject) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)


def read_json_object(path: Path) -> JsonObject | None:
    if not path.is_file():
        return None
    try:
        value: JsonValue = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise ValueError(f"invalid JSON in {path}: {error}") from error
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object in {path}")
    return value


def open_nonblocking_lock(path: Path, busy_message: str) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_CREAT | os.O_RDWR)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        os.close(descriptor)
        raise ActiveDeliver(busy_message) from error
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


@contextmanager
def driver_lock(repo: Path, phase: str) -> Generator[None]:
    """Hold the per-phase deliver lock for the lifetime of a synchronous run."""
    descriptor = open_nonblocking_lock(
        log_directory(repo, phase) / _DRIVER_LOCK,
        f"a deliver run is already active for phase {phase!r}",
    )
    try:
        yield
    finally:
        os.close(descriptor)


def stop_worker(process: ProcessHandle, lock_path: Path) -> None:
    """Stop a worker that never reported readiness and wait for its locks to release."""
    process.terminate_group()
    deadline = time.monotonic() + READY_TIMEOUT_SECONDS
    while lock_held(lock_path) and time.monotonic() < deadline:
        time.sleep(0.02)
    if lock_held(lock_path):
        process.kill_group()
        deadline = time.monotonic() + READY_TIMEOUT_SECONDS
        while lock_held(lock_path) and time.monotonic() < deadline:
            time.sleep(0.02)
    process.wait()


def lock_held(path: Path) -> bool:
    if not path.is_file():
        return False
    descriptor = os.open(path, os.O_RDWR)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(descriptor)
    return False


def runs_dir(log_dir: Path) -> Path:
    return log_dir / "runs"


def resolve_run_id(log_dir: Path, phase: str, run_id: str | None) -> str:
    if run_id is not None:
        if not run_id or Path(run_id).name != run_id:
            raise ValueError(f"invalid deliver run id: {run_id!r}")
        if not (runs_dir(log_dir) / run_id).is_dir():
            raise LookupError(f"unknown deliver run {run_id!r} for phase {phase!r}")
        return run_id
    latest = read_json_object(log_dir / _LATEST_FILE)
    found = latest.get("run_id") if latest is not None else None
    if not isinstance(found, str) or not found or Path(found).name != found:
        raise LookupError(f"no detached deliver run found for phase {phase!r}")
    if not (runs_dir(log_dir) / found).is_dir():
        raise LookupError(f"unknown deliver run {found!r} for phase {phase!r}")
    return found


def post_merge_marker(directory: Path, sha: str) -> Path:
    return directory / f"post-merge-{sha}"


def _merged_phase(
    project: Project, repo: Path, phase: str, log_dir: Path
) -> preflight.Merging | None:
    """Return the phase when its pull request is merged and a step after the merge is open."""
    found = preflight.merging(project, repo, phase)
    if found is None:
        return None
    client = github_client(found.place.repo)
    if client.pull_request_details(found.landing.number).state != "MERGED":
        return None
    sha = client.merge_commit_sha(found.landing.number)
    if pending_close(project, repo, phase) or not post_merge_marker(log_dir, sha).exists():
        return found
    raise AlreadyMerged(f"{found.landing.url} is merged as {sha}; no step after the merge is open")


def start(
    workspace: Workspace,
    start_dir: Path,
    repo: Path,
    phase: str,
    *,
    flags: RunnerFlags = NO_FLAGS,
    refresh_settings: bool = False,
) -> StartedDeliver:
    """Validate preflight and launch a detached deliver worker holding the phase lock."""
    project = workspace.open()
    refuse_job_write(project.store_path)
    log_dir = log_directory(repo, phase)
    if lock_held(log_dir / _DRIVER_LOCK):
        raise ActiveDeliver(f"a deliver run is already active for phase {phase!r}")
    merged = _merged_phase(project, repo, phase, log_dir)
    if merged is None:
        ready = preflight.prepare(project, repo, phase, flags, refresh_settings=refresh_settings)
        place_repo = ready.place.repo
    else:
        place = merged.place
        worktree = place.worktree if place.worktree.is_dir() else None
        revision = None if worktree is not None else merged.landing.head_sha
        try:
            if refresh_settings:
                resolve_current(worktree=worktree, primary=place.repo, revision=revision)
            else:
                load_saved(place.repo, phase)
        except (ProjectConfigError, SavedSettingsError) as error:
            raise preflight.Refused(str(error)) from error
        place_repo = place.repo
    driver_fd = open_nonblocking_lock(
        log_dir / _DRIVER_LOCK,
        f"a deliver run is already active for phase {phase!r}",
    )
    worker_fd: int | None = None
    try:
        run_id = uuid.uuid4().hex
        run_dir = runs_dir(log_dir) / run_id
        run_dir.mkdir(parents=True)
        code = pinned_code.export(repo, run_dir / "code")
        write_json(
            run_dir / "request.json",
            {
                "run_id": run_id,
                "phase": phase,
                "start": str(start_dir.resolve()),
                "repo": str(place_repo),
                "prefer": list(flags.prefer),
                "exclude": list(flags.exclude),
                "runner": flags.runner,
                "refresh_settings": refresh_settings,
                "settings_digest": digest_saved(place_repo, phase),
            },
        )
        worker_fd = open_nonblocking_lock(
            run_dir / _WORKER_LOCK,
            f"deliver run {run_id!r} lock is unexpectedly busy",
        )
        worker_log = run_dir / "worker.log"
        with worker_log.open("wb") as log:
            process = CliTool(repo).start_process(
                pinned_code.module_argv(
                    code,
                    "orchestra.stage.deliver.worker",
                    [str(run_dir), str(driver_fd), str(worker_fd)],
                ),
                cwd=place_repo,
                env=pinned_code.with_pin(code),
                stdout=log,
                pass_fds=(driver_fd, worker_fd),
            )
    finally:
        os.close(driver_fd)
        if worker_fd is not None:
            os.close(worker_fd)

    ready_path = run_dir / "ready.json"
    deadline = time.monotonic() + READY_TIMEOUT_SECONDS
    while not ready_path.is_file():
        if process.returncode is not None or time.monotonic() >= deadline:
            stop_worker(process, log_dir / _DRIVER_LOCK)
            raise RuntimeError(f"deliver worker {run_id} failed to start; see {worker_log}")
        time.sleep(0.02)
    ready = read_json_object(ready_path)
    worker_pid = ready.get("worker_pid") if ready is not None else None
    if not isinstance(worker_pid, int):
        stop_worker(process, log_dir / _DRIVER_LOCK)
        raise RuntimeError(f"deliver worker {run_id} wrote no worker pid to {ready_path}")
    pid = worker_pid
    write_json(log_dir / _LATEST_FILE, {"run_id": run_id})
    return StartedDeliver(
        run_id=run_id,
        pid=pid,
        log_path=log_dir / LOG_NAME,
        worker_log=worker_log,
    )


def _snapshot(log_dir: Path, run_dir: Path, phase: str, run_id: str) -> JsonObject:
    events: list[JsonValue] = list(recent_events(log_dir))
    result = read_json_object(run_dir / "result.json")
    if result is None and lock_held(run_dir / _WORKER_LOCK):
        ready = read_json_object(run_dir / "ready.json")
        pid = ready.get("worker_pid") if ready is not None else None
        payload: JsonObject = {
            "ok": True,
            "op": "deliver-poll",
            "phase": phase,
            "run_id": run_id,
            "state": RUNNING,
            "recent_events": events,
        }
        if isinstance(pid, int):
            payload["pid"] = pid
        return payload
    if result is None:
        result = read_json_object(run_dir / "result.json")
    if result is None:
        return {
            "ok": False,
            "op": "deliver-poll",
            "phase": phase,
            "run_id": run_id,
            "state": DONE,
            "reason": "crashed",
            "exit_code": 2,
            "error": f"deliver worker exited without writing {run_dir / 'result.json'}",
            "recent_events": events,
        }
    exit_code = result.get("exit_code")
    if not isinstance(exit_code, int):
        raise ValueError(f"deliver run {run_id!r} result has no integer exit_code")
    return {
        **result,
        "op": "deliver-poll",
        "phase": phase,
        "run_id": run_id,
        "state": DONE,
        "recent_events": events,
    }


def poll(
    repo: Path,
    phase: str,
    *,
    run_id: str | None = None,
    wait_s: float = 0.0,
    poll_interval_s: float = 1.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> JsonObject:
    """Return the current state of a detached deliver run, optionally waiting up to `wait_s`."""
    if not math.isfinite(wait_s) or wait_s < 0:
        raise ValueError("--wait must be a non-negative finite number")
    if not math.isfinite(poll_interval_s) or poll_interval_s <= 0:
        raise ValueError("poll_interval_s must be a positive finite number")
    log_dir = log_directory(repo, phase)
    resolved_id = resolve_run_id(log_dir, phase, run_id)
    run_dir = runs_dir(log_dir) / resolved_id
    deadline = clock() + wait_s
    while True:
        state = _snapshot(log_dir, run_dir, phase, resolved_id)
        if state["state"] != RUNNING or wait_s == 0:
            return state
        remaining = deadline - clock()
        if remaining <= 0:
            return state
        sleep(min(poll_interval_s, remaining))


def cancel(repo: Path, phase: str, *, run_id: str | None = None) -> JsonObject:
    """Send SIGTERM to the detached deliver worker's process group when still running."""
    log_dir = log_directory(repo, phase)
    resolved_id = resolve_run_id(log_dir, phase, run_id)
    run_dir = runs_dir(log_dir) / resolved_id
    state = _snapshot(log_dir, run_dir, phase, resolved_id)
    if state["state"] == DONE:
        return {
            "ok": True,
            "op": "deliver-cancel",
            "phase": phase,
            "run_id": resolved_id,
            "state": "completed",
        }
    ready = read_json_object(run_dir / "ready.json")
    pid = ready.get("worker_pid") if ready is not None else None
    if not isinstance(pid, int):
        raise RuntimeError(f"deliver run {resolved_id!r} has no worker pid in ready.json")
    try:
        os.killpg(pid, signal.SIGTERM)
    except ProcessLookupError:
        return {
            "ok": True,
            "op": "deliver-cancel",
            "phase": phase,
            "run_id": resolved_id,
            "state": "completed",
        }
    return {
        "ok": True,
        "op": "deliver-cancel",
        "phase": phase,
        "run_id": resolved_id,
        "state": "requested",
    }
