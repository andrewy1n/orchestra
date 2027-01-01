"""Live progress of one check run, stored beside the delivery logs of its phase.

The worktree and its run files go away after a merge. These files stay.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal, get_args

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.conductor.agents.telemetry import (
    TelemetryError,
    TelemetryInputError,
    phase_deliver_dir,
    process_alive,
)
from orchestra.tools.cli_tool import read_json

CheckRunEnd = Literal["running", "finished", "interrupted"]
_ENDS: tuple[CheckRunEnd, ...] = get_args(CheckRunEnd)
WAITING = "waiting"
QUEUED = "queued"
RUNNING = "running"
_PROGRESS = "progress.json"


@dataclass(frozen=True, kw_only=True)
class CheckProgress:
    name: str
    status: str = WAITING
    started_at: float | None = None
    seconds: float | None = None
    queued_s: float = 0.0
    reason: str = ""
    reused: bool = False


@dataclass(frozen=True, kw_only=True)
class CheckRunProgress:
    run_id: str
    trigger: str
    scope: str
    revision: str
    pid: int
    started_at: float
    ended_at: float | None
    state: CheckRunEnd
    checks: tuple[CheckProgress, ...]


class CheckWatch:
    """Record each check as it starts and ends. Commands write their output to `output(name)`."""

    def __init__(
        self,
        directory: Path,
        *,
        trigger: str,
        scope: str,
        revision: str,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._directory = directory
        self._clock = clock
        self._run = CheckRunProgress(
            run_id=directory.name,
            trigger=trigger,
            scope=scope,
            revision=revision,
            pid=os.getpid(),
            started_at=clock(),
            ended_at=None,
            state="running",
            checks=(),
        )

    def output(self, name: str) -> Path:
        return self._directory / f"{_checked_name(name)}.log"

    def planned(self, names: tuple[str, ...]) -> None:
        self._write(replace(self._run, checks=tuple(CheckProgress(name=name) for name in names)))

    def started(self, name: str) -> None:
        self._change(name, status=RUNNING, started_at=self._clock())

    def queued(self, name: str | None) -> None:
        if name is not None:
            self._change(name, status=QUEUED)
            return
        for check in self._run.checks:
            if check.status == QUEUED:
                self._change(check.name, status=RUNNING, started_at=self._clock())

    def finished(
        self,
        name: str,
        status: str,
        *,
        seconds: float,
        queued_s: float,
        reason: str,
        reused: bool,
        output: str,
    ) -> None:
        log = self.output(name)
        if output and not log.exists():
            log.write_text(output, encoding="utf-8")
        self._change(
            name, status=status, seconds=seconds, queued_s=queued_s, reason=reason, reused=reused
        )

    def close(self, state: CheckRunEnd) -> None:
        self._write(replace(self._run, state=state, ended_at=self._clock()))

    def _change(
        self,
        name: str,
        *,
        status: str,
        started_at: float | None = None,
        seconds: float | None = None,
        queued_s: float = 0.0,
        reason: str = "",
        reused: bool = False,
    ) -> None:
        checks = tuple(
            replace(
                check,
                status=status,
                started_at=check.started_at if started_at is None else started_at,
                seconds=seconds,
                queued_s=queued_s,
                reason=reason,
                reused=reused,
            )
            if check.name == name
            else check
            for check in self._run.checks
        )
        self._write(replace(self._run, checks=checks))

    def _write(self, run: CheckRunProgress) -> None:
        self._run = run
        self._directory.mkdir(parents=True, exist_ok=True)
        path = self._directory / _PROGRESS
        temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(_to_json(run), sort_keys=True), encoding="utf-8")
        os.replace(temporary, path)


def watch_checks(
    repo: Path,
    phase: str,
    *,
    trigger: str,
    scope: str,
    revision: str,
    clock: Callable[[], float] = time.time,
) -> CheckWatch | None:
    """Watch a check run of a phase that has a delivery. Other runs leave no files."""
    directory = phase_deliver_dir(repo, phase)
    if not directory.is_dir():
        return None
    run_id = uuid.uuid4().hex
    return CheckWatch(
        directory / "checks" / run_id,
        trigger=trigger,
        scope=scope,
        revision=revision,
        clock=clock,
    )


def read_check_runs_progress(repo: Path, phase: str) -> tuple[CheckRunProgress, ...]:
    """Return the check runs of one phase, oldest first."""
    found = [
        _read(path) for path in (phase_deliver_dir(repo, phase) / "checks").glob(f"*/{_PROGRESS}")
    ]
    return tuple(sorted(found, key=lambda run: run.started_at))


def check_output_path(repo: Path, phase: str, run_id: str, name: str) -> Path:
    return (
        phase_deliver_dir(repo, phase)
        / "checks"
        / _checked_name(run_id)
        / (f"{_checked_name(name)}.log")
    )


def _checked_name(name: str) -> str:
    if not name or name in (".", "..") or Path(name).name != name:
        raise TelemetryInputError(f"invalid name {name!r}")
    return name


def _to_json(run: CheckRunProgress) -> JsonObject:
    checks: list[JsonValue] = [
        {
            "name": check.name,
            "status": check.status,
            "started_at": check.started_at,
            "seconds": check.seconds,
            "queued_s": check.queued_s,
            "reason": check.reason,
            "reused": check.reused,
        }
        for check in run.checks
    ]
    return {
        "run_id": run.run_id,
        "trigger": run.trigger,
        "scope": run.scope,
        "revision": run.revision,
        "pid": run.pid,
        "started_at": run.started_at,
        "ended_at": run.ended_at,
        "state": run.state,
        "checks": checks,
    }


def _read(path: Path) -> CheckRunProgress:
    value = read_json(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise TelemetryError(f"{path}: value is not a JSON object")
    try:
        run = _from_json(value)
    except TelemetryError as error:
        raise TelemetryError(f"{path}: {error}") from error
    if run.state == "running" and not process_alive(run.pid):
        return replace(run, state="interrupted")
    return run


def _from_json(value: JsonObject) -> CheckRunProgress:
    state = _end(value.get("state"))
    checks = value.get("checks")
    started_at = _number(value, "started_at")
    if state is None or not isinstance(checks, list) or started_at is None:
        raise TelemetryError("check progress has no state, checks or start time")
    pid = value.get("pid")
    if isinstance(pid, bool) or not isinstance(pid, int):
        raise TelemetryError("pid must be an integer")
    return CheckRunProgress(
        run_id=_text(value, "run_id"),
        trigger=_text(value, "trigger"),
        scope=_text(value, "scope"),
        revision=_text(value, "revision"),
        pid=pid,
        started_at=started_at,
        ended_at=_number(value, "ended_at"),
        state=state,
        checks=tuple(_check(item) for item in checks),
    )


def _end(value: JsonValue) -> CheckRunEnd | None:
    for end in _ENDS:
        if end == value:
            return end
    return None


def _check(value: JsonValue) -> CheckProgress:
    if not isinstance(value, dict):
        raise TelemetryError("check is not a JSON object")
    return CheckProgress(
        name=_text(value, "name"),
        status=_text(value, "status"),
        started_at=_number(value, "started_at"),
        seconds=_number(value, "seconds"),
        queued_s=_number(value, "queued_s") or 0.0,
        reason=_text(value, "reason"),
        reused=value.get("reused") is True,
    )


def _text(value: JsonObject, key: str) -> str:
    found = value.get(key)
    if not isinstance(found, str):
        raise TelemetryError(f"{key} must be text")
    return found


def _number(value: JsonObject, key: str) -> float | None:
    found = value.get(key)
    if found is None:
        return None
    if isinstance(found, bool) or not isinstance(found, int | float):
        raise TelemetryError(f"{key} must be a number")
    return float(found)
