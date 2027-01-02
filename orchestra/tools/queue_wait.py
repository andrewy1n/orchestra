"""The host verification lanes, and the signal that a process of a job waits for one."""

from __future__ import annotations

import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import tempfile
import time
import uuid
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from orchestra.tools.cli_tool import JsonValue, ProcessLock

LOCK_DIR = "ORCHESTRA_VERIFICATION_LOCK_DIR"
WAIT_DIR = "ORCHESTRA_QUEUE_WAIT_DIR"
_SMALL_LANE = "small"
_ENTRY_PREFIX = "entry-"
_ENTRY_FILE = "entry.json"
_HOLD_PREFIX = "holds-"
_HOLD_LIMIT = 10
DEFAULT_HOLD_S = 120.0
OVERDUE_FRACTION = 0.1
_LOCK_LINE = re.compile(r"^\S+\s+FLOCK\s+\S+\s+\S+\s+\S+\s+([0-9a-fA-F]+):([0-9a-fA-F]+):(\d+)\s")


def lane_directory(env: Mapping[str, str], *, small: bool = False) -> Path:
    directory = Path(env.get(LOCK_DIR, "/tmp/orchestra-verification-v1"))
    if not directory.is_absolute():
        raise ValueError(f"{LOCK_DIR} must be an absolute directory")
    return directory / _SMALL_LANE if small else directory


def create_lanes(env: Mapping[str, str]) -> None:
    for small in (False, True):
        lane_directory(env, small=small).mkdir(exist_ok=True)


@contextmanager
def signalled() -> Generator[None]:
    """Report to the parent of this job that this process waits."""
    root = os.environ.get(WAIT_DIR)
    if not root or not Path(root).is_dir():
        yield
        return
    with (
        tempfile.TemporaryDirectory(dir=root, ignore_cleanup_errors=True) as marker,
        ProcessLock.open(Path(marker)) as lock,
    ):
        lock.acquire()
        yield


def anyone_waits(directory: Path) -> bool:
    """Report whether a live process holds a wait signal in `directory`."""
    for marker in directory.glob("*"):
        if marker.is_dir() and not marker.is_symlink():
            with ProcessLock.open(marker) as lock:
                if not lock.acquire(blocking=False, shared=True):
                    return True
    return False


@dataclass
class QueueEntry:
    directory: Path
    descriptor: int
    name: str
    data: dict[str, JsonValue]

    def becoming_holder(self) -> None:
        started = time.monotonic()
        self.data["role"] = "holder"
        self.data["hold_started"] = started
        _write_json(self.directory / _ENTRY_FILE, self.data)


def _open_existing(directory: Path) -> int | None:
    try:
        return os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    # nosemgrep: orchestra.fail-loud-except -- an unreadable queue entry is not live; the OS lock decides
    except OSError:
        return None


def _is_live(directory: Path) -> bool:
    descriptor = _open_existing(directory)
    if descriptor is None:
        return False
    try:
        stat = os.fstat(descriptor)
        identity = (os.major(stat.st_dev), os.minor(stat.st_dev), stat.st_ino)
        try:
            text = Path("/proc/locks").read_text(encoding="utf-8")
        # nosemgrep: orchestra.fail-loud-except -- a failed liveness probe never stops or delays a run
        except OSError:
            return False
        for line in text.splitlines():
            match = _LOCK_LINE.match(line)
            if match is None:
                continue
            key = (int(match.group(1), 16), int(match.group(2), 16), int(match.group(3)))
            if key == identity:
                return True
        return False
    finally:
        os.close(descriptor)


def _lock_entry(directory: Path) -> int | None:
    descriptor = _open_existing(directory)
    if descriptor is None:
        return None
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(descriptor)
        return None
    return descriptor


def _read_json(path: Path) -> JsonValue | None:
    try:
        value: JsonValue = json.loads(path.read_text(encoding="utf-8"))
    # nosemgrep: orchestra.fail-loud-except -- a bad queue file is absent from the forecast only
    except (OSError, ValueError):
        return None
    return value


def _read_json_object(path: Path) -> dict[str, JsonValue] | None:
    value = _read_json(path)
    return value if isinstance(value, dict) else None


def _write_json(path: Path, data: dict[str, JsonValue]) -> bool:
    try:
        path.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
    # nosemgrep: orchestra.fail-loud-except -- a queue entry that cannot be written never delays a run
    except OSError:
        return False
    return True


def _prediction(value: float | None) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _hold_path(lane: Path, name: str) -> Path:
    digest = hashlib.sha256(name.encode("utf-8")).hexdigest()[:24]
    return lane / f"{_HOLD_PREFIX}{digest}.json"


def _hold_times(lane: Path, name: str) -> tuple[float, ...]:
    data = _read_json_object(_hold_path(lane, name))
    if data is None:
        return ()
    raw = data.get("seconds")
    if not isinstance(raw, list):
        return ()
    values: list[float] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            continue
        number = float(item)
        if math.isfinite(number) and number >= 0:
            values.append(number)
    return tuple(values)


def _recent_hold(lane: Path, name: str) -> float:
    times = _hold_times(lane, name)
    return float(statistics.median(times)) if times else DEFAULT_HOLD_S


def _record_hold(lane: Path, name: str, seconds: float) -> None:
    if not math.isfinite(seconds) or seconds < 0:
        return
    values = [*_hold_times(lane, name), seconds][-_HOLD_LIMIT:]
    _write_json(
        _hold_path(lane, name),
        {"name": name, "seconds": [float(value) for value in values]},
    )


def _close_entry(directory: Path, descriptor: int) -> None:
    shutil.rmtree(directory, ignore_errors=True)
    try:
        os.close(descriptor)
    # nosemgrep: orchestra.fail-loud-except -- the entry is gone; a close failure changes nothing
    except OSError:
        return


def _create_entry(
    lane: Path, name: str, predicted_s: float | None, *, holder: bool
) -> QueueEntry | None:
    directory = lane / (
        f"{_ENTRY_PREFIX}{time.monotonic_ns():020d}-{os.getpid()}-{uuid.uuid4().hex[:12]}"
    )
    try:
        directory.mkdir()
    # nosemgrep: orchestra.fail-loud-except -- a read-only lane publishes no entry; the lane lock still holds
    except OSError:
        return None
    descriptor = _lock_entry(directory)
    if descriptor is None:
        shutil.rmtree(directory, ignore_errors=True)
        return None
    now = time.monotonic()
    data: dict[str, JsonValue] = {
        "name": name,
        "predicted_s": _prediction(predicted_s),
        "role": "holder" if holder else "waiter",
        "since": now,
        "hold_started": now if holder else None,
    }
    if not _write_json(directory / _ENTRY_FILE, data):
        _close_entry(directory, descriptor)
        return None
    return QueueEntry(directory, descriptor, name, data)


def _finish_entry(lane: Path, entry: QueueEntry) -> None:
    started = entry.data.get("hold_started")
    if isinstance(started, (int, float)) and not isinstance(started, bool):
        _record_hold(lane, entry.name, max(0.0, time.monotonic() - float(started)))
    _close_entry(entry.directory, entry.descriptor)


@contextmanager
def queue_entry(
    lane: Path,
    name: str,
    predicted_s: float | None,
    *,
    holder: bool,
) -> Generator[QueueEntry | None]:
    """Publish a live queue entry for a holder or waiter; failures leave no entry."""
    entry = _create_entry(lane, name, predicted_s, holder=holder)
    try:
        yield entry
    finally:
        if entry is not None:
            _finish_entry(lane, entry)


def _entry_prediction(data: dict[str, JsonValue], lane: Path) -> float:
    raw = data.get("predicted_s")
    if (
        isinstance(raw, (int, float))
        and not isinstance(raw, bool)
        and math.isfinite(raw)
        and raw >= 0
    ):
        return float(raw)
    name = data.get("name")
    if isinstance(name, str) and name:
        return _recent_hold(lane, name)
    return DEFAULT_HOLD_S


def _holder_remaining(data: dict[str, JsonValue], lane: Path, now: float) -> float:
    total = _entry_prediction(data, lane)
    raw = data.get("hold_started")
    elapsed = 0.0
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and math.isfinite(raw):
        elapsed = max(0.0, now - float(raw))
    if elapsed >= total:
        return OVERDUE_FRACTION * elapsed
    return total - elapsed


def predicted_wait(directory: Path, *, now: float | None = None) -> float:
    """Return the predicted wait for a new arrival at `directory`."""
    if not directory.is_dir():
        return 0.0
    current = time.monotonic() if now is None else now
    try:
        paths = sorted(directory.glob(f"{_ENTRY_PREFIX}*"))
    # nosemgrep: orchestra.fail-loud-except -- an unlistable lane only loses the wait forecast
    except OSError:
        return 0.0
    holders: list[dict[str, JsonValue]] = []
    waiters: list[dict[str, JsonValue]] = []
    for path in paths:
        if path.is_symlink() or not path.is_dir():
            continue
        if not _is_live(path):
            continue
        data = _read_json_object(path / _ENTRY_FILE)
        if data is None:
            continue
        role = data.get("role")
        if role == "holder":
            holders.append(data)
        elif role == "waiter":
            waiters.append(data)
    total = 0.0
    if _is_live(directory):
        if holders:
            total += sum(_holder_remaining(data, directory, current) for data in holders)
        else:
            total += DEFAULT_HOLD_S
    for waiter in waiters:
        total += _entry_prediction(waiter, directory)
    return max(0.0, total)
