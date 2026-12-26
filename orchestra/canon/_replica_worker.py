"""Child process that owns one libsql connection.

Run as `python -I _replica_worker.py <request fd> <reply fd>`. The module imports only the
standard library and libsql, so it starts fast under the `-I` flag.
"""

from __future__ import annotations

import faulthandler
import marshal
import os
import struct
import sys
from collections.abc import Sequence
from typing import Protocol


class _Cursor(Protocol):
    rowcount: int

    def fetchall(self) -> Sequence[Sequence[object]] | None: ...


class _Connection(Protocol):
    def execute(self, sql: str, parameters: tuple[object, ...], /) -> _Cursor: ...
    def executescript(self, sql: str, /) -> object: ...
    def sync(self) -> object: ...
    def commit(self) -> None: ...
    def rollback(self) -> None: ...
    def close(self) -> None: ...


_HEADER = struct.Struct(">I")


def _read(descriptor: int, size: int) -> bytes | None:
    data = bytearray()
    while len(data) < size:
        chunk = os.read(descriptor, size - len(data))
        if not chunk:
            if data:
                raise EOFError("request ended inside a frame")
            return None
        data.extend(chunk)
    return bytes(data)


def _write(descriptor: int, message: object) -> None:
    body = marshal.dumps(message)  # pyright: ignore[reportArgumentType] -- typeshed has no recursive wire type
    data = memoryview(_HEADER.pack(len(body)) + body)
    while data:
        data = data[os.write(descriptor, data) :]


def _serve(
    connection: _Connection | None, call: str, args: tuple[object, ...]
) -> tuple[_Connection | None, object]:
    if call == "connect":
        import importlib

        libsql = importlib.import_module("libsql")
        path, sync_url, auth_token = args
        return libsql.connect(
            str(path), sync_url=str(sync_url), auth_token=str(auth_token), isolation_level=None
        ), None
    if connection is None:
        raise RuntimeError(f"{call} before connect")
    if call == "execute":
        sql, parameters = args
        if not isinstance(sql, str) or not isinstance(parameters, tuple):
            raise TypeError("execute needs a statement and a tuple of parameters")
        cursor = connection.execute(sql, tuple(item for item in parameters))  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        return connection, ([tuple(row) for row in cursor.fetchall() or ()], cursor.rowcount)
    if call == "executescript":
        (script,) = args
        if not isinstance(script, str):
            raise TypeError("executescript needs a script")
        connection.executescript(script)
    elif call == "sync":
        connection.sync()
    elif call == "commit":
        connection.commit()
    elif call == "rollback":
        connection.rollback()
    elif call == "close":
        connection.close()
    else:
        raise RuntimeError(f"unknown call {call}")
    return connection, None


def main(request: int, reply: int) -> None:
    connection: _Connection | None = None
    while True:
        header = _read(request, _HEADER.size)
        if header is None:
            return
        body = _read(request, _HEADER.unpack(header)[0])
        if body is None:
            raise EOFError("request ended inside a frame")
        call, limit, args = marshal.loads(body)
        faulthandler.dump_traceback_later(limit, exit=True)
        try:
            connection, value = _serve(connection, call, args)
            answer: tuple[object, ...] = ("ok", value)
        except Exception as error:
            answer = ("error", type(error).__name__, str(error))
        finally:
            faulthandler.cancel_dump_traceback_later()
        _write(reply, answer)


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]))
