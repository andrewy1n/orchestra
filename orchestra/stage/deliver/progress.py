"""One line per event on the stream, and the run log beside it.

`run.json`, `events.jsonl` and `jobs.jsonl` share the run directory. `run.log`
and the stderr stream stay the human-readable record.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.conductor.agents.telemetry import (
    DeliverEvent,
    EventKind,
    EventOwner,
    JobEndEntry,
    JobLogEntry,
    JobStartEntry,
    RunFlags,
    RunState,
    RunTime,
    StoredRunStatus,
    TelemetryError,
    append_event,
    append_job,
    append_run_time,
    event_to_json,
    job_to_json,
    phase_deliver_dir,
    read_run_state,
    read_run_times,
    write_run_state,
)
from orchestra.stage.deliver.evidence import StopReason, stop_owner

LOG_NAME = "run.log"
_EXCERPT_LIMIT = 240
_SUMMARY_LIMIT = 500


def now_text() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def timestamp_from_unix(value: float) -> str:
    return datetime.fromtimestamp(value, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def excerpt_text(text: str, limit: int = _EXCERPT_LIMIT) -> str | None:
    compact = " ".join(text.split())
    if not compact:
        return None
    if len(compact) <= limit:
        return compact
    return compact[:limit]


def summary_text(text: str) -> str:
    compact = " ".join(text.split())
    if not compact:
        return "blocked"
    if len(compact) <= _SUMMARY_LIMIT:
        return compact
    return compact[:_SUMMARY_LIMIT]


def json_strings(items: Iterable[str]) -> list[JsonValue]:
    return [item for item in items]


def json_object(**entries: JsonValue) -> JsonObject:
    return dict(entries)


def log_directory(repo: Path, phase: str) -> Path:
    return phase_deliver_dir(repo, phase)


def recent_events(directory: Path, limit: int = 10) -> list[str]:
    path = directory / LOG_NAME
    if limit <= 0 or not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    return lines[-limit:]


class Progress:
    def __init__(self, directory: Path, stream: TextIO, *, repo: Path, phase: str) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.directory: Path = directory
        self.repo: Path = repo
        self.phase: str = phase
        self._stream: TextIO = stream
        self._lock: threading.Lock = threading.Lock()
        self._state: RunState | None = None
        self._recorded: bool = False

    def open_run(self, flags: RunFlags, *, stage: str = "start", pid: int | None = None) -> None:
        now = now_text()
        state = RunState(
            pid=os.getpid() if pid is None else pid,
            phase=self.phase,
            status="running",
            stage=stage,
            started_at=now,
            updated_at=now,
            flags=flags,
        )
        with self._lock:
            previous = read_run_state(self.repo, self.phase)
            times = read_run_times(self.repo, self.phase)
            if previous is not None and previous.status in (
                "stopped",
                "done",
                "blocked",
                "failed",
            ):
                self._record_missing_time(previous, times, by_start=True)
            self._state = state
            self._recorded = False
            write_run_state(self.repo, state)

    def update_run(
        self,
        *,
        status: StoredRunStatus | None = None,
        stage: str | None = None,
        waiting_until: str | None = None,
        waiting_reason: str | None = None,
        blocker: str | None = None,
        clear_waiting: bool = False,
        clear_blocker: bool = False,
    ) -> None:
        with self._lock:
            state = self._state
            if state is None:
                raise TelemetryError("run is not open")
            if clear_waiting:
                next_until: str | None = None
                next_reason: str | None = None
            elif waiting_until is not None or waiting_reason is not None:
                next_until = state.waiting_until if waiting_until is None else waiting_until
                next_reason = state.waiting_reason if waiting_reason is None else waiting_reason
            else:
                next_until = state.waiting_until
                next_reason = state.waiting_reason
            if clear_blocker:
                next_blocker = None
            elif blocker is not None:
                next_blocker = blocker
            else:
                next_blocker = state.blocker
            updated = replace(
                state,
                status=state.status if status is None else status,
                stage=state.stage if stage is None else stage,
                updated_at=now_text(),
                waiting_until=next_until,
                waiting_reason=next_reason,
                blocker=next_blocker,
            )
            self._state = updated
            write_run_state(self.repo, updated)
            if updated.status in ("done", "blocked", "failed") and not self._recorded:
                self._record_missing_time(
                    updated, read_run_times(self.repo, self.phase), by_start=False
                )
                self._recorded = True

    def _record_missing_time(
        self, state: RunState, times: list[RunTime], *, by_start: bool
    ) -> None:
        interval = RunTime(started_at=state.started_at, ended_at=state.updated_at)
        recorded = (
            any(item.started_at == state.started_at for item in times)
            if by_start
            else interval in times
        )
        if not recorded:
            append_run_time(self.repo, self.phase, interval)

    def finish_run(self, status: StoredRunStatus, blocker: str | None = None) -> None:
        self.update_run(
            status=status,
            blocker=blocker,
            clear_waiting=True,
            clear_blocker=blocker is None,
        )

    def structured_event(
        self,
        kind: EventKind,
        summary: str,
        *,
        group: str,
        scope: str,
        issue: str | None = None,
        stats: JsonObject | None = None,
        fields: JsonObject | None = None,
        excerpt: str | None = None,
        owner: EventOwner | None = None,
    ) -> None:
        event = DeliverEvent(
            at=datetime.now(UTC).isoformat(),
            group=group,
            scope=scope,
            kind=kind,
            summary=summary,
            issue=issue,
            stats={} if stats is None else stats,
            fields={} if fields is None else fields,
            excerpt=excerpt,
            owner=owner,
        )
        with self._lock:
            self._save_event(event)

    def _save_event(self, event: DeliverEvent) -> None:
        append_event(self.repo, self.phase, event)

    def _save_job(self, entry: JobLogEntry) -> None:
        append_job(self.repo, self.phase, entry)

    def record_blocked(self, group: str, scope: str, text: str, *, reason: StopReason) -> None:
        self.structured_event(
            "BLOCKED",
            summary_text(text),
            group=group,
            scope=scope,
            issue="blocked",
            owner=stop_owner(reason),
            fields=json_object(reason=reason),
            excerpt=excerpt_text(text),
        )

    def job_start(self, entry: JobStartEntry) -> None:
        self._append_job(entry)

    def job_end(self, entry: JobEndEntry) -> None:
        self._append_job(entry)

    def _append_job(self, entry: JobLogEntry) -> None:
        with self._lock:
            self._save_job(entry)

    def _append(self, text: str) -> None:
        with (self.directory / LOG_NAME).open("a", encoding="utf-8") as log:
            log.write(text.rstrip() + "\n")

    def event(self, line: str) -> None:
        with self._lock:
            print(line, file=self._stream, flush=True)
            self._append(line)

    def detail(self, title: str, text: str) -> None:
        with self._lock:
            self._append(f"--- {title}\n{text}")

    def file(self, name: str, text: str) -> Path:
        with self._lock:
            number = sum(1 for _ in self.directory.glob("[0-9]*")) + 1
            path = self.directory / f"{number:04d}-{name}"
            path.write_text(text, encoding="utf-8")
            return path


class ReviewProgress(Progress):
    """A journal for a job outside a delivery: its own directory and no run state."""

    def _save_event(self, event: DeliverEvent) -> None:
        self._append_line("events.jsonl", event_to_json(event))

    def _save_job(self, entry: JobLogEntry) -> None:
        self._append_line("jobs.jsonl", job_to_json(entry))

    def _append_line(self, name: str, entry: JsonObject) -> None:
        with (self.directory / name).open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry, sort_keys=True) + "\n")

    def update_run(
        self,
        *,
        status: StoredRunStatus | None = None,
        stage: str | None = None,
        waiting_until: str | None = None,
        waiting_reason: str | None = None,
        blocker: str | None = None,
        clear_waiting: bool = False,
        clear_blocker: bool = False,
    ) -> None:
        return None
