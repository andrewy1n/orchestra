from __future__ import annotations

import fcntl
import json
import os
import signal
import sys
import time
import uuid
from collections.abc import Collection
from pathlib import Path

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.conductor.verification.levels.suite_dir import ignore_run_files
from orchestra.conductor.verification.levels.worker import write_json
from orchestra.tools import CliTool

READY_TIMEOUT_SECONDS = 10.0
RUNNING = "running"
DONE = "done"


def _runs_dir(root: Path) -> Path:
    return root / ".suite" / "levels"


def run_dir(root: Path, run_id: str) -> Path:
    if not run_id or Path(run_id).name != run_id:
        raise ValueError(f"invalid run id: {run_id!r}")
    path = _runs_dir(root) / run_id
    if not path.is_dir():
        raise ValueError(f"unknown levels run: {run_id}")
    return path


def read_request(root: Path, run_id: str) -> JsonObject:
    request: JsonValue = json.loads(
        (run_dir(root, run_id) / "request.json").read_text(encoding="utf-8")
    )
    if not isinstance(request, dict):
        raise ValueError(f"invalid request for levels run {run_id}")
    return request


def start(
    root: Path,
    trigger: str,
    revision: str,
    base: str | None,
    store: Path | None = None,
    *,
    kind: str | None = None,
    domain: str | None = None,
    phase: str | None = None,
    only_checks: Collection[str] | None = None,
) -> str:
    run_id = uuid.uuid4().hex
    ignore_run_files(root)
    directory = _runs_dir(root) / run_id
    directory.mkdir(parents=True)
    only: JsonValue = None
    if only_checks is not None:
        names: list[JsonValue] = []
        for name in sorted(only_checks):
            names.append(name)
        only = names
    request: JsonObject = {
        "run_id": run_id,
        "root": str(root),
        "trigger": trigger,
        "revision": revision,
        "base": base,
        "store": str(store.resolve()) if store else None,
        "kind": kind,
        "domain": domain,
        "phase": phase,
        "only_checks": only,
    }
    write_json(directory / "request.json", request)
    lock = os.open(directory / "worker.lock", os.O_CREAT | os.O_RDWR)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with (directory / "worker.log").open("wb") as log:
            process = CliTool(root).start_process(
                [
                    sys.executable,
                    "-m",
                    "orchestra.conductor.verification.levels.worker",
                    str(directory),
                    str(lock),
                ],
                cwd=root,
                stdout=log,
                pass_fds=(lock,),
            )
    finally:
        os.close(lock)
    deadline = time.monotonic() + READY_TIMEOUT_SECONDS
    while not (directory / "ready.json").is_file():
        if process.returncode is not None or time.monotonic() >= deadline:
            raise RuntimeError(f"levels worker failed to start; see {directory / 'worker.log'}")
        time.sleep(0.02)
    return run_id


def _worker_alive(directory: Path) -> bool:
    lock = os.open(directory / "worker.lock", os.O_RDWR)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    finally:
        os.close(lock)
    return False


def _read_result(directory: Path) -> JsonObject | None:
    path = directory / "result.json"
    if not path.is_file():
        return None
    value: JsonValue = json.loads(path.read_text(encoding="utf-8"))
    return value if isinstance(value, dict) else None


def poll(root: Path, run_id: str) -> JsonObject:
    directory = run_dir(root, run_id)
    result = _read_result(directory)
    if result is None and _worker_alive(directory):
        state: JsonObject = {"run_id": run_id, "state": RUNNING}
        ready = json.loads((directory / "ready.json").read_text(encoding="utf-8"))
        if "queued_check" in ready:
            state["queued_check"] = ready["queued_check"]
        return state
    if result is None:
        result = _read_result(directory)
    if result is None:
        return {"run_id": run_id, "state": DONE, "reason": "crashed", "results": []}
    return {**result, "state": DONE}


def cancel(root: Path, run_id: str) -> str:
    directory = run_dir(root, run_id)
    if poll(root, run_id)["state"] == DONE:
        return "completed"
    ready = json.loads((directory / "ready.json").read_text(encoding="utf-8"))
    try:
        os.killpg(int(ready["worker_pid"]), signal.SIGTERM)
    except ProcessLookupError:
        return "completed"
    return "requested"
