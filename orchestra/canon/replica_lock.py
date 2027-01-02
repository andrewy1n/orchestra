"""Coordinate access to the Turso replica directory."""

from __future__ import annotations

import fcntl
import os
import random
import threading
import time
from collections.abc import Generator
from contextlib import contextmanager, suppress
from pathlib import Path

from orchestra.canon.errors import StoreError, StoreLockError

DEFAULT_WAIT = 90.0


class _HeldLocks(threading.local):
    def __init__(self) -> None:
        self.descriptors: dict[tuple[int, int, int], int] = {}


_held = _HeldLocks()


def held_descriptor(directory: Path) -> int | None:
    """Return the lock descriptor that the current thread holds for the directory."""
    stat = os.stat(directory)
    return _held.descriptors.get((os.getpid(), stat.st_dev, stat.st_ino))


def _holder(stat: os.stat_result) -> str:
    device = f"{os.major(stat.st_dev):02x}:{os.minor(stat.st_dev):02x}:{stat.st_ino}"
    locks: list[str] = []
    # nosemgrep: orchestra.fail-loud-suppress -- the holder is optional detail in a lock error message
    with suppress(OSError):
        locks = Path("/proc/locks").read_text().splitlines()
    for line in locks:
        fields = line.split()
        if len(fields) >= 6 and fields[1] == "FLOCK" and fields[5] == device:
            pid = fields[4]
            # nosemgrep: orchestra.fail-loud-suppress -- the command name is optional detail in a lock error message
            with suppress(OSError):
                command = Path(f"/proc/{pid}/comm").read_text(errors="replace").strip()
                return f" (held by PID {pid}, {command})"
            return f" (held by PID {pid})"
    return ""


@contextmanager
def replica_lock(
    directory: Path, *, exclusive: bool, deadline: float | None = None
) -> Generator[None]:
    started = time.monotonic()
    if deadline is None:
        deadline = started + DEFAULT_WAIT
    held = _held.descriptors
    try:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    except OSError as exc:
        raise StoreError(f"cannot open replica lock for {directory}: {exc}") from exc
    try:
        stat = os.fstat(fd)
        key = (os.getpid(), stat.st_dev, stat.st_ino)
        if key in held:
            if exclusive:
                raise StoreLockError(
                    f"cannot lock replica {directory} after 0 seconds: current thread holds the lock"
                )
            yield
            return

        mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        while True:
            try:
                # nosemgrep: orchestra.fail-loud-suppress -- a held lock is retried until the deadline, which raises
                with suppress(BlockingIOError):
                    fcntl.flock(fd, mode | fcntl.LOCK_NB)
                    break
            except OSError as exc:
                raise StoreError(f"cannot lock replica {directory}: {exc}") from exc
            now = time.monotonic()
            if now >= deadline:
                raise StoreLockError(
                    f"cannot lock replica {directory} after {now - started:.3f} seconds"
                    f"{_holder(stat)}"
                )
            time.sleep(min(deadline - now, random.uniform(0.01, 0.03)))
        held[key] = fd
        try:
            yield
        finally:
            del held[key]
    finally:
        os.close(fd)
