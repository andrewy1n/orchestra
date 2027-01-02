"""Per-phase deliver run, event, and job logs under the git common directory.

The contract lives in `orchestra.conductor` so a deliver writer and a dashboard
reader can share it without `dashboard` importing `orchestra.stage`.
"""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal, TypeVar, get_args

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.conductor.agents.types import ErrorKind, Status
from orchestra.config.agent_config import POLICIES, Policy
from orchestra.tools.cli_tool import read_json
from orchestra.tools.errors import OrchestraError
from orchestra.tools.git import Git

RunStatus = Literal["running", "waiting", "done", "blocked", "failed", "stopped"]
StoredRunStatus = Literal["running", "waiting", "done", "blocked", "failed"]
EventKind = Literal[
    "WAVE",
    "ROUTING",
    "FAULT",
    "REFUSED",
    "JOB",
    "MERGE",
    "VERIFY",
    "REPAIR",
    "WAIT",
    "BLOCKED",
]
EventOwner = Literal["runner", "contract", "outside-the-diff", "code", "environment"]
_EVENT_OWNERS: tuple[EventOwner, ...] = get_args(EventOwner)
_STORED_STATUSES: tuple[StoredRunStatus, ...] = get_args(StoredRunStatus)
_EVENT_KINDS: tuple[EventKind, ...] = get_args(EventKind)
_JOB_STATUSES: tuple[Status, ...] = get_args(Status)
_ERROR_KINDS: tuple[ErrorKind, ...] = get_args(ErrorKind)
_Row = TypeVar("_Row")


class TelemetryError(OrchestraError, RuntimeError):
    pass


class TelemetryInputError(TelemetryError):
    """The caller named a phase or transcript that the contract rejects."""


class TranscriptNotFound(TelemetryError):
    """The named transcript is not in the phase deliver directory."""


@dataclass(frozen=True, kw_only=True)
class RunFlags:
    prefer: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    runner: str | None = None


@dataclass(frozen=True, kw_only=True)
class RunState:
    pid: int
    phase: str
    status: RunStatus
    stage: str
    started_at: str
    updated_at: str
    flags: RunFlags = RunFlags()
    waiting_until: str | None = None
    waiting_reason: str | None = None
    blocker: str | None = None
    run_id: str | None = None


@dataclass(frozen=True, kw_only=True)
class RunTime:
    started_at: str
    ended_at: str
    run_id: str | None = None


@dataclass(frozen=True, kw_only=True)
class DeliverEvent:
    at: str
    group: str
    scope: str
    kind: EventKind
    summary: str
    issue: str | None = None
    stats: JsonObject = field(default_factory=dict)
    fields: JsonObject = field(default_factory=dict)
    excerpt: str | None = None
    owner: EventOwner | None = None


@dataclass(frozen=True, kw_only=True)
class JobStartEntry:
    job_id: str
    at: str
    role: str
    name: str
    runner: str
    event: Literal["start"] = "start"
    model: str | None = None
    prompt_file: str | None = None
    transcript_file: str | None = None
    members: tuple[str, ...] = ()


@dataclass(frozen=True, kw_only=True)
class JobEndEntry:
    role: str
    name: str
    runner: str
    status: Status
    error_kind: ErrorKind
    duration_s: float
    pool: tuple[str, ...]
    policy: Policy
    dropped: tuple[str, ...]
    tier_moves: tuple[str, ...]
    job_id: str
    at: str
    event: Literal["end"] = "end"
    model: str | None = None
    prompt_file: str | None = None
    transcript_file: str | None = None
    tokens_total: int | None = None
    cost_usd: float | None = None
    members: tuple[str, ...] = ()


JobLogEntry = JobStartEntry | JobEndEntry


@dataclass(frozen=True, kw_only=True)
class LegacyJobEntry:
    """One finished job from a log written before start and end lines.

    `pool`, `policy`, `dropped` and `tier_moves` are None in the oldest variant.
    """

    role: str
    name: str
    runner: str
    status: Status
    error_kind: ErrorKind
    duration_s: float
    model: str | None
    tokens_total: int | None
    cost_usd: float | None
    pool: tuple[str, ...] | None
    policy: Policy | None
    dropped: tuple[str, ...] | None
    tier_moves: tuple[str, ...] | None


JobRecord = JobLogEntry | LegacyJobEntry

_LEGACY_BASE_KEYS = frozenset(
    {
        "role",
        "name",
        "status",
        "error_kind",
        "runner",
        "model",
        "tokens_total",
        "cost_usd",
        "duration_s",
    }
)
_LEGACY_ROUTED_KEYS = frozenset({"pool", "policy", "dropped", "tier_moves"})


def deliver_root(repo: Path) -> Path:
    return Git(repo).common_dir() / "orchestra" / "deliver"


def phase_deliver_dir(repo: Path, phase: str) -> Path:
    _check_phase(phase)
    return deliver_root(repo) / phase


def run_state_path(repo: Path, phase: str) -> Path:
    return phase_deliver_dir(repo, phase) / "run.json"


def events_path(repo: Path, phase: str) -> Path:
    return phase_deliver_dir(repo, phase) / "events.jsonl"


def jobs_path(repo: Path, phase: str) -> Path:
    return phase_deliver_dir(repo, phase) / "jobs.jsonl"


def run_times_path(repo: Path, phase: str) -> Path:
    return phase_deliver_dir(repo, phase) / "run-times.jsonl"


def write_run_state(repo: Path, state: RunState) -> None:
    if state.status == "stopped":
        raise TelemetryError("stopped is reported when the driver pid is gone; it is not stored")
    if state.pid <= 0:
        raise TelemetryError("pid must be a positive integer")
    _atomic_write(run_state_path(repo, state.phase), _dump(run_state_to_json(state)))


def read_run_state(repo: Path, phase: str) -> RunState | None:
    """Return the run record. A `running` or `waiting` record whose pid is gone is `stopped`."""
    path = run_state_path(repo, phase)
    if not path.is_file():
        return None
    try:
        state = parse_run_state(_object_text(path.read_text(encoding="utf-8")))
    except TelemetryError as exc:
        raise TelemetryError(f"{path}: {exc}") from exc
    if state.phase != phase:
        raise TelemetryError(f"{path} records phase {state.phase!r}")
    if state.status in ("running", "waiting") and not _process_alive(state.pid):
        return replace(state, status="stopped")
    return state


def append_event(repo: Path, phase: str, event: DeliverEvent) -> None:
    _append_jsonl(events_path(repo, phase), event_to_json(event))


def read_events(repo: Path, phase: str) -> list[DeliverEvent]:
    return _read_jsonl(events_path(repo, phase), parse_event)


def append_job(repo: Path, phase: str, entry: JobLogEntry) -> None:
    _append_jsonl(jobs_path(repo, phase), job_to_json(entry))


def read_jobs(repo: Path, phase: str) -> list[JobRecord]:
    return _read_jsonl(jobs_path(repo, phase), parse_job)


def append_run_time(repo: Path, phase: str, run_time: RunTime) -> None:
    path = run_times_path(repo, phase)
    if path.is_file():
        _read_jsonl(path, parse_run_time)
    _append_jsonl(path, run_time_to_json(run_time))


def read_run_times(repo: Path, phase: str) -> list[RunTime]:
    return _read_jsonl(run_times_path(repo, phase), parse_run_time)


def run_time_recorded(
    times: Sequence[RunTime], state: RunState, *, match_started: bool = False
) -> bool:
    if state.run_id is not None:
        return any(item.run_id == state.run_id for item in times)
    return any(
        item.started_at == state.started_at and (match_started or item.ended_at == state.updated_at)
        for item in times
    )


def ensure_run_time(
    repo: Path,
    phase: str,
    state: RunState,
    *,
    times: Sequence[RunTime] | None = None,
    match_started: bool = False,
) -> bool:
    existing = read_run_times(repo, phase) if times is None else times
    if run_time_recorded(existing, state, match_started=match_started):
        return False
    append_run_time(
        repo,
        phase,
        RunTime(started_at=state.started_at, ended_at=state.updated_at, run_id=state.run_id),
    )
    return True


def read_deliver_transcript(repo: Path, phase: str, name: str) -> str:
    """Read one bare `.transcript` or `.md` file inside the phase deliver directory."""
    return _transcript_path(repo, phase, name).read_text(encoding="utf-8")


def read_deliver_transcript_tail(
    repo: Path, phase: str, name: str, max_bytes: int
) -> tuple[bytes, bool]:
    """Read at most the last `max_bytes` of one transcript. The flag is true when bytes were cut."""
    path = _transcript_path(repo, phase, name)
    with path.open("rb") as handle:
        size = handle.seek(0, os.SEEK_END)
        start = max(0, size - max_bytes)
        handle.seek(start)
        return handle.read(size - start), start > 0


def read_transcript_from(repo: Path, phase: str, name: str, offset: int) -> bytes:
    """Read one transcript from byte `offset` to its end."""
    with _transcript_path(repo, phase, name).open("rb") as handle:
        handle.seek(offset)
        return handle.read()


def _transcript_path(repo: Path, phase: str, name: str) -> Path:
    _check_transcript_name(name)
    directory = phase_deliver_dir(repo, phase)
    root = directory.resolve()
    deliver = deliver_root(repo).resolve()
    if not root.is_relative_to(deliver):
        raise TelemetryInputError("phase deliver directory escapes the deliver root")
    candidate = directory / name
    try:
        resolved = candidate.resolve(strict=True)
    except FileNotFoundError:
        raise TranscriptNotFound(
            f"transcript {name!r} is not in the phase deliver directory"
        ) from None
    if not resolved.is_relative_to(root):
        raise TelemetryInputError(
            f"transcript {name!r} resolves outside the phase deliver directory"
        )
    if not resolved.is_file():
        raise TelemetryInputError(f"transcript {name!r} is not a file")
    return resolved


def run_state_to_json(state: RunState) -> JsonObject:
    flags: JsonObject = {
        "prefer": _json_strings(state.flags.prefer),
        "exclude": _json_strings(state.flags.exclude),
    }
    if state.flags.runner is not None:
        flags["runner"] = state.flags.runner
    entry: JsonObject = {
        "pid": state.pid,
        "phase": state.phase,
        "status": state.status,
        "stage": state.stage,
        "started_at": state.started_at,
        "updated_at": state.updated_at,
        "flags": flags,
    }
    _put(entry, "waiting_until", state.waiting_until)
    _put(entry, "waiting_reason", state.waiting_reason)
    _put(entry, "blocker", state.blocker)
    _put(entry, "run_id", state.run_id)
    return entry


def parse_run_state(entry: JsonObject) -> RunState:
    status = _stored_status(entry.get("status"))
    pid = _required_int(entry, "pid")
    if pid <= 0:
        raise TelemetryError("pid must be a positive integer")
    return RunState(
        pid=pid,
        phase=_required_phase(entry),
        status=status,
        stage=_required_text(entry, "stage"),
        started_at=_required_text(entry, "started_at"),
        updated_at=_required_text(entry, "updated_at"),
        flags=_parse_flags(entry.get("flags")),
        waiting_until=_optional_text(entry, "waiting_until"),
        waiting_reason=_optional_text(entry, "waiting_reason"),
        blocker=_optional_text(entry, "blocker"),
        run_id=_optional_text(entry, "run_id"),
    )


def run_time_to_json(run_time: RunTime) -> JsonObject:
    entry: JsonObject = {"started_at": run_time.started_at, "ended_at": run_time.ended_at}
    _put(entry, "run_id", run_time.run_id)
    return entry


def parse_run_time(entry: JsonObject) -> RunTime:
    started = _required_text(entry, "started_at")
    ended = _required_text(entry, "ended_at")
    parse_timestamp(started)
    parse_timestamp(ended)
    return RunTime(
        started_at=started,
        ended_at=ended,
        run_id=_optional_text(entry, "run_id"),
    )


def parse_timestamp(text: str) -> datetime:
    candidate = f"{text[:-1]}+00:00" if text.endswith("Z") else text
    try:
        value = datetime.fromisoformat(candidate)
    except ValueError as exc:
        raise TelemetryError(f"timestamp {text!r} is not ISO 8601") from exc
    if value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise TelemetryError(f"timestamp {text!r} is not UTC")
    return value.astimezone(UTC)


def event_to_json(event: DeliverEvent) -> JsonObject:
    entry: JsonObject = {
        "at": event.at,
        "group": event.group,
        "scope": event.scope,
        "kind": event.kind,
        "summary": event.summary,
        "stats": event.stats,
        "fields": event.fields,
    }
    _put(entry, "issue", event.issue)
    _put(entry, "excerpt", event.excerpt)
    _put(entry, "owner", event.owner)
    return entry


def parse_event(entry: JsonObject) -> DeliverEvent:
    return DeliverEvent(
        at=_required_text(entry, "at"),
        group=_required_text(entry, "group"),
        scope=_required_text(entry, "scope"),
        kind=_event_kind(entry.get("kind")),
        summary=_required_text(entry, "summary"),
        issue=_optional_text(entry, "issue"),
        stats=_optional_object(entry, "stats"),
        fields=_optional_object(entry, "fields"),
        excerpt=_optional_text(entry, "excerpt"),
        owner=_event_owner(entry["owner"]) if "owner" in entry else None,
    )


def job_to_json(entry: JobLogEntry) -> JsonObject:
    if isinstance(entry, JobStartEntry):
        body: JsonObject = {
            "event": entry.event,
            "job_id": entry.job_id,
            "at": entry.at,
            "role": entry.role,
            "name": entry.name,
            "runner": entry.runner,
        }
        _put(body, "model", entry.model)
        _put(body, "prompt_file", entry.prompt_file)
        _put(body, "transcript_file", entry.transcript_file)
        _put_members(body, entry.members)
        return body
    body = {
        "event": entry.event,
        "role": entry.role,
        "name": entry.name,
        "runner": entry.runner,
        "status": entry.status,
        "error_kind": entry.error_kind,
        "duration_s": entry.duration_s,
        "pool": _json_strings(entry.pool),
        "policy": entry.policy,
        "dropped": _json_strings(entry.dropped),
        "tier_moves": _json_strings(entry.tier_moves),
        "job_id": entry.job_id,
        "at": entry.at,
    }
    _put(body, "model", entry.model)
    _put(body, "prompt_file", entry.prompt_file)
    _put(body, "transcript_file", entry.transcript_file)
    _put(body, "tokens_total", entry.tokens_total)
    _put(body, "cost_usd", entry.cost_usd)
    _put_members(body, entry.members)
    return body


def parse_job(entry: JsonObject) -> JobRecord:
    """Parse one jobs.jsonl object."""
    if "event" not in entry:
        return _parse_legacy_job(entry)
    event = _required_text(entry, "event")
    if event == "start":
        return _parse_job_start(entry)
    if event == "end":
        return _parse_job_end(entry)
    raise TelemetryError("event must be start or end")


def _parse_legacy_job(entry: JsonObject) -> LegacyJobEntry:
    keys = frozenset(entry)
    if keys != _LEGACY_BASE_KEYS and keys != _LEGACY_BASE_KEYS | _LEGACY_ROUTED_KEYS:
        raise TelemetryError(
            f"event is required; keys {sorted(keys)} match no legacy job summary either"
        )
    routed = "pool" in entry
    return LegacyJobEntry(
        role=_required_text(entry, "role"),
        name=_required_text(entry, "name"),
        runner=_required_text(entry, "runner"),
        status=_job_status(entry.get("status")),
        error_kind=_error_kind(entry.get("error_kind")),
        duration_s=_required_number(entry, "duration_s"),
        model=_optional_text(entry, "model"),
        tokens_total=_optional_int(entry, "tokens_total"),
        cost_usd=_optional_number(entry, "cost_usd"),
        pool=_required_strings(entry, "pool") if routed else None,
        policy=_policy(entry.get("policy")) if routed else None,
        dropped=_required_strings(entry, "dropped") if routed else None,
        tier_moves=_required_strings(entry, "tier_moves") if routed else None,
    )


def _parse_job_start(entry: JsonObject) -> JobStartEntry:
    return JobStartEntry(
        job_id=_required_text(entry, "job_id"),
        at=_required_text(entry, "at"),
        role=_required_text(entry, "role"),
        name=_required_text(entry, "name"),
        runner=_required_text(entry, "runner"),
        model=_optional_text(entry, "model"),
        prompt_file=_optional_text(entry, "prompt_file"),
        transcript_file=_optional_text(entry, "transcript_file"),
        members=_optional_strings(entry, "members"),
    )


def _parse_job_end(entry: JsonObject) -> JobEndEntry:
    return JobEndEntry(
        role=_required_text(entry, "role"),
        name=_required_text(entry, "name"),
        runner=_required_text(entry, "runner"),
        status=_job_status(entry.get("status")),
        error_kind=_error_kind(entry.get("error_kind")),
        duration_s=_required_number(entry, "duration_s"),
        pool=_required_strings(entry, "pool"),
        policy=_policy(entry.get("policy")),
        dropped=_required_strings(entry, "dropped"),
        tier_moves=_required_strings(entry, "tier_moves"),
        job_id=_required_text(entry, "job_id"),
        at=_required_text(entry, "at"),
        model=_optional_text(entry, "model"),
        prompt_file=_optional_text(entry, "prompt_file"),
        transcript_file=_optional_text(entry, "transcript_file"),
        tokens_total=_optional_int(entry, "tokens_total"),
        cost_usd=_optional_number(entry, "cost_usd"),
        members=_optional_strings(entry, "members"),
    )


def _parse_flags(value: JsonValue | None) -> RunFlags:
    if value is None:
        return RunFlags()
    if not isinstance(value, dict):
        raise TelemetryError("flags must be an object")
    runner = value.get("runner")
    if runner is not None and not isinstance(runner, str):
        raise TelemetryError("flags.runner must be a string")
    return RunFlags(
        prefer=_strings(value.get("prefer"), "flags.prefer"),
        exclude=_strings(value.get("exclude"), "flags.exclude"),
        runner=runner,
    )


def _strings(value: JsonValue | None, label: str) -> tuple[str, ...]:
    if value is None:
        return ()
    return _string_tuple(value, label)


def _required_strings(entry: JsonObject, key: str) -> tuple[str, ...]:
    if key not in entry:
        raise TelemetryError(f"{key} is required")
    return _string_tuple(entry[key], key)


def _optional_strings(entry: JsonObject, key: str) -> tuple[str, ...]:
    if key not in entry or entry[key] is None:
        return ()
    return _string_tuple(entry[key], key)


def _put_members(entry: JsonObject, members: tuple[str, ...]) -> None:
    if members:
        entry["members"] = _json_strings(members)


def _string_tuple(value: JsonValue, label: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise TelemetryError(f"{label} must be a list of strings")
    names = tuple(item for item in value if isinstance(item, str))
    if len(names) != len(value):
        raise TelemetryError(f"{label} must be a list of strings")
    return names


def _required_phase(entry: JsonObject) -> str:
    phase = _required_text(entry, "phase")
    _check_phase(phase)
    return phase


def _required_text(entry: JsonObject, key: str) -> str:
    if key not in entry:
        raise TelemetryError(f"{key} is required")
    value = entry[key]
    if isinstance(value, str):
        return value
    raise TelemetryError(f"{key} must be a string")


def _optional_text(entry: JsonObject, key: str) -> str | None:
    if key not in entry or entry[key] is None:
        return None
    value = entry[key]
    if isinstance(value, str):
        return value
    raise TelemetryError(f"{key} must be a string")


def _required_int(entry: JsonObject, key: str) -> int:
    if key not in entry:
        raise TelemetryError(f"{key} is required")
    return _int(entry[key], key)


def _optional_int(entry: JsonObject, key: str) -> int | None:
    if key not in entry or entry[key] is None:
        return None
    return _int(entry[key], key)


def _int(value: JsonValue, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TelemetryError(f"{label} must be an integer")
    return value


def _required_number(entry: JsonObject, key: str) -> float:
    if key not in entry:
        raise TelemetryError(f"{key} is required")
    return _number(entry[key], key)


def _optional_number(entry: JsonObject, key: str) -> float | None:
    if key not in entry or entry[key] is None:
        return None
    return _number(entry[key], key)


def _number(value: JsonValue, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TelemetryError(f"{label} must be a number")
    return float(value)


def _optional_object(entry: JsonObject, key: str) -> JsonObject:
    if key not in entry or entry[key] is None:
        return {}
    value = entry[key]
    if isinstance(value, dict):
        return value
    raise TelemetryError(f"{key} must be an object")


def _stored_status(value: JsonValue | None) -> StoredRunStatus:
    for status in _STORED_STATUSES:
        if value == status:
            return status
    raise TelemetryError("status must be running, waiting, done, blocked, or failed")


def _event_kind(value: JsonValue | None) -> EventKind:
    for kind in _EVENT_KINDS:
        if value == kind:
            return kind
    raise TelemetryError(
        "kind must be WAVE, ROUTING, FAULT, REFUSED, JOB, MERGE, VERIFY, REPAIR, WAIT, or BLOCKED"
    )


def _event_owner(value: JsonValue) -> EventOwner:
    for owner in _EVENT_OWNERS:
        if value == owner:
            return owner
    raise TelemetryError("owner must be runner, contract, outside-the-diff, code, or environment")


def _job_status(value: JsonValue | None) -> Status:
    for status in _JOB_STATUSES:
        if value == status:
            return status
    raise TelemetryError("status must be ok, error, or timeout")


def _error_kind(value: JsonValue | None) -> ErrorKind:
    for kind in _ERROR_KINDS:
        if value == kind:
            return kind
    raise TelemetryError("error_kind must be none, rate_limit, auth, crash, or output")


def _policy(value: JsonValue | None) -> Policy:
    for policy in POLICIES:
        if value == policy:
            return policy
    raise TelemetryError("policy must be preference, least-used, round-robin, or weighted")


def _check_phase(phase: str) -> None:
    if phase in {"", ".", ".."} or "/" in phase or "\\" in phase or "\x00" in phase:
        raise TelemetryInputError(f"phase {phase!r} is not a single directory name")


def _check_transcript_name(name: str) -> None:
    if name in {"", ".", ".."} or "/" in name or "\\" in name or "\x00" in name or ".." in name:
        raise TelemetryInputError(f"transcript {name!r} is not a bare filename")
    if not name.endswith((".transcript", ".md")):
        raise TelemetryInputError(f"transcript {name!r} must end in .transcript or .md")


def process_alive(pid: int) -> bool:
    return _process_alive(pid)


def _process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    # nosemgrep: orchestra.fail-loud-except -- ESRCH is the answer: the process is gone
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _put(entry: JsonObject, key: str, value: JsonValue | None) -> None:
    if value is not None:
        entry[key] = value


def _json_strings(items: tuple[str, ...]) -> list[JsonValue]:
    return [item for item in items]


def _dump(entry: JsonObject) -> str:
    return json.dumps(entry, sort_keys=True) + "\n"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    temporary = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _append_jsonl(path: Path, entry: JsonObject) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.write(_dump(entry))
        handle.flush()


def _read_jsonl(path: Path, parse: Callable[[JsonObject], _Row]) -> list[_Row]:
    try:
        stream = path.open(encoding="utf-8")
    # nosemgrep: orchestra.fail-loud-except -- a missing telemetry file has zero rows
    except FileNotFoundError:
        return []
    with stream as handle:
        fcntl.flock(handle, fcntl.LOCK_SH)
        text = handle.read()
    rows: list[_Row] = []
    for number, line in enumerate(text.splitlines(), 1):
        label = f"{path}:{number}"
        try:
            rows.append(parse(_object_text(line)))
        except TelemetryError as exc:
            raise TelemetryError(f"{label}: {exc}") from exc
    return rows


def _object_text(text: str) -> JsonObject:
    parsed = read_json(text)
    if isinstance(parsed, dict):
        return parsed
    raise TelemetryError("value is not a JSON object")
