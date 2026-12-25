from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

from orchestra.canon.types import JsonObject
from orchestra.conductor.agents.telemetry import phase_deliver_dir


def write_run(
    repo: Path,
    phase: str,
    run_id: str,
    started: datetime,
    *,
    minutes: float = 10,
    result: JsonObject | None = None,
    worker_pid: int = 2**22 + 1,
) -> Path:
    """Write one run directory as the deliver worker leaves it. No `result` leaves no result file."""
    directory = phase_deliver_dir(repo, phase) / "runs" / run_id
    directory.mkdir(parents=True)
    ready: JsonObject = {"worker_pid": worker_pid, "started_at": started.timestamp()}
    (directory / "ready.json").write_text(json.dumps(ready), encoding="utf-8")
    last = directory / "worker.log"
    last.touch()
    if result is not None:
        last = directory / "result.json"
        last.write_text(json.dumps(result), encoding="utf-8")
    ended = (started + timedelta(minutes=minutes)).timestamp()
    os.utime(last, (ended, ended))
    return directory


def crashed(phase: str, error: str) -> JsonObject:
    return {"ok": False, "exit_code": 2, "reason": "crashed", "error": f"{phase}: {error}"}


def blocked(blocker: str) -> JsonObject:
    return {
        "ok": False,
        "exit_code": 1,
        "reason": "completed",
        "result": "draft",
        "blocker": blocker,
    }


def finished(result: str = "ready") -> JsonObject:
    return {"ok": True, "exit_code": 0, "reason": "completed", "result": result, "blocker": ""}


CANCELLED: JsonObject = {"ok": False, "exit_code": 2, "reason": "cancelled", "error": "cancelled"}
