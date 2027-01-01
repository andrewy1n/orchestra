"""Host-wide lanes for disk- and CPU-intensive verification."""

from __future__ import annotations

import json
import os
import shlex
import sys
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path

from orchestra.tools import queue_wait
from orchestra.tools.cli_tool import ProcessHandle, ProcessLock

LOCK_DIR = queue_wait.LOCK_DIR
OWNER = "ORCHESTRA_VERIFICATION_OWNER"
WORKERS = "PYTEST_XDIST_AUTO_NUM_WORKERS"
JOB_PYTEST_PATHS = "ORCHESTRA_JOB_PYTEST_PATHS"
_PATH_OPTIONS = frozenset(
    {"-c", "--confcutdir", "--rootdir", "--basetemp", "--ignore", "--deselect"}
)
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


def job_pytest_paths(root: Path, checks: Sequence[tuple[str, str | None]]) -> str:
    """The test paths of each `(command, cwd)` check, for the job variable."""
    found: list[list[str]] = []
    for command, cwd in checks:
        words = shlex.split(command)
        start = next((at for at, word in enumerate(words) if Path(word).name == "pytest"), None)
        if start is None:
            continue
        base = root / (cwd or "")
        paths = [
            os.path.relpath(base / word, root)
            for before, word in zip(words[start:], words[start + 1 :], strict=False)
            if not word.startswith("-") and before not in _PATH_OPTIONS and (base / word).exists()
        ]
        if paths:
            found.append(sorted(paths))
    return json.dumps(found)


def inherited() -> bool:
    """Tell whether a parent process already holds a host slot."""
    owner = os.environ.get(OWNER)
    if not owner or not owner.isdecimal():
        return False
    pid = int(owner)
    return 0 < pid < 2**31 and pid != os.getpid() and ProcessHandle.pid_exists(pid)


def announce_queue(name: str) -> None:
    print(f"{name}: queued for host verification", file=sys.stderr, flush=True)


def predicted_wait(*, small: bool = False) -> float:
    """Return the predicted wait for a new arrival at the host slot."""
    directory = queue_wait.lane_directory(os.environ, small=small)
    return queue_wait.predicted_wait(directory)


@contextmanager
def verification_slot(
    name: str,
    on_queue: QueueCallback | None = None,
    *,
    small: bool = False,
    predicted_s: float | None = None,
) -> Generator[float]:
    if inherited():
        yield 0.0
        return
    if small:
        queue_wait.lane_directory(os.environ).mkdir(exist_ok=True)
    directory = queue_wait.lane_directory(os.environ, small=small)
    with ProcessLock.open(directory) as lock:
        waited = 0.0
        if not lock.acquire(blocking=False):
            started = time.monotonic()
            with queue_wait.queue_entry(directory, name, predicted_s, holder=False) as entry:
                if on_queue is None:
                    announce_queue(name)
                else:
                    on_queue(name)
                try:
                    with queue_wait.signalled():
                        lock.acquire()
                    if entry is not None:
                        entry.becoming_holder()
                finally:
                    if on_queue is not None:
                        on_queue(None)
                waited = time.monotonic() - started
                yield waited
            return
        with queue_wait.queue_entry(directory, name, predicted_s, holder=True):
            yield waited
