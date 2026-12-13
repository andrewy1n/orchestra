"""One host-wide lane for disk- and CPU-intensive verification."""

from __future__ import annotations

import os
import sys
import time
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from pathlib import Path

from orchestra.tools.cli_tool import ProcessHandle, ProcessLock

LOCK_DIR = "ORCHESTRA_VERIFICATION_LOCK_DIR"
OWNER = "ORCHESTRA_VERIFICATION_OWNER"
WORKERS = "PYTEST_XDIST_AUTO_NUM_WORKERS"
QueueCallback = Callable[[str | None], None]


def worker_limit() -> int:
    cpus = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()
    return max(1, (cpus or 1) // 2)


def child_environment(env: Mapping[str, str]) -> dict[str, str]:
    limit = worker_limit()
    requested = env.get(WORKERS)
    if requested is not None:
        limit = min(limit, int(requested))
        if limit < 0:
            raise ValueError(f"{WORKERS} must be non-negative")
    return {WORKERS: str(limit), OWNER: str(os.getpid())}


@contextmanager
def exported(settings: Mapping[str, str]) -> Generator[None]:
    original = {key: os.environ.get(key) for key in settings}
    try:
        os.environ.update(settings)
        yield
    finally:
        for key, value in original.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _inherited() -> bool:
    owner = os.environ.get(OWNER)
    if not owner or not owner.isdecimal():
        return False
    pid = int(owner)
    return 0 < pid < 2**31 and pid != os.getpid() and ProcessHandle.pid_exists(pid)


@contextmanager
def verification_slot(name: str, on_queue: QueueCallback | None = None) -> Generator[float]:
    if _inherited():
        yield 0.0
        return
    directory = Path(os.environ.get(LOCK_DIR, "/tmp/orchestra-verification-v1"))
    if not directory.is_absolute():
        raise ValueError(f"{LOCK_DIR} must be an absolute directory")
    with ProcessLock.open(directory) as lock:
        waited = 0.0
        if not lock.acquire(blocking=False):
            started = time.monotonic()
            if on_queue is None:
                print(f"{name}: queued for host verification", file=sys.stderr, flush=True)
            else:
                on_queue(name)
            try:
                lock.acquire()
            finally:
                if on_queue is not None:
                    on_queue(None)
            waited = time.monotonic() - started
        yield waited
