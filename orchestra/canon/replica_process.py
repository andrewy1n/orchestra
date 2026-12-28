"""Run one libsql connection in a child process that ends itself after a time limit."""

from __future__ import annotations

import os
import select
import struct
import sys
import threading
import time
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import TypeAlias

from orchestra.canon._replica_wire import pack, unpack
from orchestra.canon.errors import StoreError
from orchestra.canon.remote import DEFAULT_AUTH_TOKEN_ENV
from orchestra.tools.cli_tool import CliTool, ProcessHandle
from orchestra.tools.errors import OrchestraError

CALL_LIMIT = 60.0
DOWNLOAD_LIMIT = 600.0
REPLY_GRACE = 5.0
EXIT_WAIT = 5.0

_WORKER = Path(__file__).with_name("_replica_worker.py")
_HEADER = struct.Struct(">I")


class ReplicaProcessError(OrchestraError):
    """A libsql call in the child process raised an error."""


Wire: TypeAlias = None | bool | int | float | str | bytes | tuple["Wire", ...] | list["Wire"]


def _wire(value: object) -> Wire:
    if value is None or isinstance(value, bool | int | float | str | bytes):
        return value
    raise StoreError(f"cannot send a {type(value).__name__} to libsql")


class ReplicaResult:
    def __init__(self, rows: Sequence[tuple[object, ...]], rowcount: int) -> None:
        self._rows = list(rows)
        self._next = 0
        self.rowcount = rowcount

    def __iter__(self) -> Iterator[tuple[object, ...]]:
        return self

    def __next__(self) -> tuple[object, ...]:
        row = self.fetchone()
        if row is None:
            raise StopIteration
        return row

    def fetchone(self) -> tuple[object, ...] | None:
        if self._next >= len(self._rows):
            return None
        self._next += 1
        return self._rows[self._next - 1]

    def fetchall(self) -> list[tuple[object, ...]]:
        rows = self._rows[self._next :]
        self._next = len(self._rows)
        return rows


def _items(value: object) -> tuple[object, ...]:
    return tuple(value) if isinstance(value, tuple) else ()  # pyright: ignore[reportUnknownArgumentType, reportUnknownVariableType]


def _sequence(value: object) -> list[object]:
    if not isinstance(value, list):
        raise StoreError("libsql returned a malformed result")
    return list(value)  # pyright: ignore[reportUnknownArgumentType]


class _PipeClosed(Exception):
    pass


def _child_environment() -> dict[str, str]:
    return {name: value for name, value in os.environ.items() if name != DEFAULT_AUTH_TOKEN_ENV}


def _read_exact(descriptor: int, size: int, deadline: float) -> bytes:
    data = bytearray()
    while len(data) < size:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([descriptor], [], [], remaining)[0]:
            raise _PipeClosed
        chunk = os.read(descriptor, size - len(data))
        if not chunk:
            raise _PipeClosed
        data.extend(chunk)
    return bytes(data)


class ReplicaProcess:
    """A `DbConnection` and `SyncConnection` whose libsql calls run in a child process.

    The child inherits `lock_descriptor`, so the replica lock stays held until the child has
    ended, also when this process dies first.
    """

    def __init__(
        self,
        db_path: Path,
        sync_url: str,
        auth_token: str,
        *,
        lock_descriptor: int | None = None,
        first_download: bool = False,
        call_limit: float = CALL_LIMIT,
        download_limit: float = DOWNLOAD_LIMIT,
    ) -> None:
        self._guard = threading.Lock()
        self._call_limit = call_limit
        self._download_limit = download_limit
        self._downloading = first_download
        self._broken = False
        self._closed = False
        self._ended = False
        request_read, self._request = os.pipe()
        self._reply, reply_write = os.pipe()
        try:
            self._process: ProcessHandle = CliTool(db_path.parent).start_process(
                [sys.executable, "-I", str(_WORKER), str(request_read), str(reply_write)],
                env=_child_environment(),
                pass_fds=(request_read, reply_write)
                + (() if lock_descriptor is None else (lock_descriptor,)),
            )
        except BaseException:
            os.close(self._request)
            os.close(self._reply)
            raise
        finally:
            os.close(request_read)
            os.close(reply_write)
        try:
            self._call("connect", (str(db_path), sync_url, auth_token))
        except BaseException:
            self._closed = True
            self._end()
            raise

    @property
    def pid(self) -> int:
        return self._process.pid

    def _limit(self, call: str) -> float:
        # Any sync downloads the full store when the primary starts a new generation.
        if call == "sync" or (self._downloading and call == "connect"):
            return self._download_limit
        return self._call_limit

    def _call(self, call: str, args: tuple[Wire, ...] = ()) -> object:
        with self._guard:
            if self._broken or self._closed:
                raise StoreError(f"libsql {call} refused: the child process has ended")
            return self._exchange(call, args)

    def _exchange(self, call: str, args: tuple[Wire, ...]) -> object:
        limit = self._limit(call)
        body = pack((call, limit, args))
        try:
            data = memoryview(_HEADER.pack(len(body)) + body)
            while data:
                data = data[os.write(self._request, data) :]
            deadline = time.monotonic() + limit + REPLY_GRACE
            size = _HEADER.unpack(_read_exact(self._reply, _HEADER.size, deadline))[0]
            answer: object = unpack(_read_exact(self._reply, size, deadline))
        except (OSError, _PipeClosed) as error:
            self._broken = True
            self._end()
            message = f"libsql {call} ended without an answer (limit {limit:g} seconds)"
            if call == "commit":
                message += "; the commit result is unknown. Read the record before a new attempt"
            raise StoreError(message) from error
        reply = _items(answer)
        if len(reply) == 3 and reply[0] == "error":
            raise ReplicaProcessError(f"{reply[1]}: {reply[2]}")
        if len(reply) != 2 or reply[0] != "ok":
            raise StoreError(f"libsql {call} returned a malformed answer")
        if call == "sync":
            self._downloading = False
        return reply[1]

    def _end(self) -> None:
        if not self._ended:
            self._ended = True
            os.close(self._request)
            os.close(self._reply)
        deadline = time.monotonic() + EXIT_WAIT
        while self._process.returncode is None and time.monotonic() < deadline:
            time.sleep(0.01)
        if self._process.returncode is None:
            self._process.kill_group()
            self._process.wait()

    def execute(self, sql: str, parameters: Sequence[object] = (), /) -> ReplicaResult:
        value = self._call("execute", (sql, tuple(_wire(item) for item in parameters)))
        pair = _items(value)
        if len(pair) != 2 or not isinstance(pair[1], int):
            raise StoreError("libsql execute returned a malformed result")
        return ReplicaResult([_items(row) for row in _sequence(pair[0])], pair[1])

    def executescript(self, sql: str, /) -> None:
        self._call("executescript", (sql,))

    def sync(self) -> None:
        self._call("sync")

    def commit(self) -> None:
        self._call("commit")

    def rollback(self) -> None:
        self._call("rollback")

    def close(self) -> None:
        with self._guard:
            if self._closed:
                return
            self._closed = True
            try:
                if not self._broken:
                    self._exchange("close", ())
            finally:
                self._end()
