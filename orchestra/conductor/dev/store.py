from __future__ import annotations

import json
import os
import shutil
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import TypeGuard

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.conductor.dev.paths import ensure_private_dir
from orchestra.tools.cli_tool import ProcessIdentity, ProcessLock

METADATA_NAME = "metadata.json"
POLICY_NAME = "policy.json"
LOCK_NAME = "lock"
OPERATION_NAME = "operations"
LOG_DIR = "logs"
DATA_DIR = "data"
TMP_DIR = "tmp"
STOP_NAME = "stop"
_LOG_LINE_BUDGET = 200


def metadata_path(root: Path) -> Path:
    return root / METADATA_NAME


def read_metadata(root: Path) -> JsonObject | None:
    path = metadata_path(root)
    if not path.is_file():
        return None
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"cannot read runtime metadata: {error}") from error
    parsed = _json_object(loaded)
    if parsed is None:
        raise ValueError("runtime metadata must be a JSON object")
    return parsed


def policy_path(root: Path) -> Path:
    return root / POLICY_NAME


def read_policy(root: Path) -> JsonObject | None:
    path = policy_path(root)
    if not path.is_file():
        return None
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"cannot read runtime policy: {error}") from error
    parsed = _json_object(loaded)
    if parsed is None:
        raise ValueError("runtime policy must be a JSON object")
    return parsed


def write_policy(root: Path, payload: Mapping[str, JsonValue]) -> None:
    ensure_private_dir(root)
    path = policy_path(root)
    temporary = root / f".{POLICY_NAME}.tmp"
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, text.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(temporary, path)
    path.chmod(0o600)


@contextmanager
def metadata_lock(root: Path) -> Generator[None]:
    directory = root / LOCK_NAME
    ensure_private_dir(directory)
    with ProcessLock.open(directory) as lock:
        lock.acquire()
        yield


@contextmanager
def operation_lease(root: Path) -> Generator[None]:
    """Mark an operation on this environment as in progress until the block or process ends."""
    directory = root / OPERATION_NAME
    ensure_private_dir(directory)
    with ProcessLock.open(directory) as lock:
        lock.acquire(shared=True)
        yield


@contextmanager
def idle_operations(root: Path) -> Generator[bool]:
    """Yield whether no operation lease is held, and keep new leases out while held."""
    directory = root / OPERATION_NAME
    ensure_private_dir(directory)
    with ProcessLock.open(directory) as lock:
        yield lock.acquire(blocking=False)


def write_metadata(root: Path, payload: Mapping[str, JsonValue]) -> None:
    ensure_private_dir(root)
    path = metadata_path(root)
    temporary = root / f".{METADATA_NAME}.tmp"
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, text.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    os.replace(temporary, path)
    path.chmod(0o600)


def identity_json(identity: ProcessIdentity) -> dict[str, JsonValue]:
    return {
        "pid": identity.pid,
        "start_time": identity.start_time,
        "marker": identity.marker,
        "pgid": identity.pgid,
    }


def _json_object(value: object) -> JsonObject | None:
    if not isinstance(value, dict):
        return None
    parsed: JsonObject = {}
    for key, item in value.items():  # pyright: ignore[reportUnknownVariableType]  # json.loads keys and values stay unknown until validated.
        if not isinstance(key, str) or not _is_json_value(item):  # pyright: ignore[reportUnknownArgumentType]  # json.loads values stay unknown until validated.
            return None
        parsed[key] = item
    return parsed


def _is_json_value(value: object) -> TypeGuard[JsonValue]:
    if value is None or isinstance(value, (bool, int, float, str)):
        return True
    if isinstance(value, list):
        return all(
            _is_json_value(item)  # pyright: ignore[reportUnknownArgumentType]  # json.loads list items stay unknown until validated.
            for item in value  # pyright: ignore[reportUnknownVariableType]  # json.loads list items stay unknown until validated.
        )
    if isinstance(value, dict):
        return _json_object(value) is not None  # pyright: ignore[reportUnknownArgumentType]  # json.loads objects stay unknown until validated.
    return False


def parse_identity(value: object) -> ProcessIdentity | None:
    parsed = _json_object(value)
    if parsed is None:
        return None
    pid = parsed.get("pid")
    start_time = parsed.get("start_time")
    marker = parsed.get("marker")
    pgid = parsed.get("pgid")
    if (
        type(pid) is not int
        or type(start_time) is not int
        or not isinstance(marker, str)
        or type(pgid) is not int
    ):
        return None
    return ProcessIdentity(pid, start_time, marker, pgid)


def remove_tree(path: Path) -> None:
    """Delete `path` and its contents, including read-only directories, without following links."""
    if not os.path.lexists(path):
        return
    if path.is_symlink() or not path.is_dir():
        path.unlink()
        return
    path.chmod(0o700)
    for directory, children, _files in os.walk(path):
        for child in children:
            target = os.path.join(directory, child)
            if not os.path.islink(target):
                os.chmod(target, 0o700)
    shutil.rmtree(path)


def open_private_log(path: Path) -> int:
    ensure_private_dir(path.parent)
    return os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)


def read_log_tail(path: Path, *, limit: int = 40) -> str:
    if not path.is_file():
        return ""
    window = limit * _LOG_LINE_BUDGET
    with path.open("rb") as handle:
        size = handle.seek(0, os.SEEK_END)
        handle.seek(max(0, size - window))
        text = handle.read().decode("utf-8", errors="replace")
    return "\n".join(text.splitlines()[-limit:])
