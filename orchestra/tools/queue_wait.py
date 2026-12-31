"""The host verification lanes, and the signal that a process of a job waits for one."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path

from orchestra.tools.cli_tool import ProcessLock

LOCK_DIR = "ORCHESTRA_VERIFICATION_LOCK_DIR"
WAIT_DIR = "ORCHESTRA_QUEUE_WAIT_DIR"
_SMALL_LANE = "small"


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
