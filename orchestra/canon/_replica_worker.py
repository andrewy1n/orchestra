"""Child process that owns one libsql connection.

Run as `python -I _replica_worker.py <request fd> <reply fd>`. The module imports only the
standard library and libsql, so it starts fast under the `-I` flag.
"""

from __future__ import annotations

import faulthandler
import importlib.util
import os
import struct
import sys
from collections.abc import Callable, Sequence
from typing import Protocol

_WIRE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_replica_wire.py")
_WIRE_SPEC = importlib.util.spec_from_file_location("_replica_wire", _WIRE_PATH)
if _WIRE_SPEC is None or _WIRE_SPEC.loader is None:
    raise RuntimeError("replica wire codec is missing")
_WIRE = importlib.util.module_from_spec(_WIRE_SPEC)
_WIRE_SPEC.loader.exec_module(_WIRE)
_pack: Callable[[object], bytes] = _WIRE.pack
_unpack: Callable[[bytes], object] = _WIRE.unpack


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
    body = _pack(message)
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
        unpacked = _unpack(body)
        if not isinstance(unpacked, tuple) or len(unpacked) != 3:  # pyright: ignore[reportUnknownArgumentType] -- wire tuples have unknown element types until unpacked
            raise RuntimeError("malformed replica request")
        call: object = unpacked[0]  # pyright: ignore[reportUnknownVariableType] -- wire tuple elements are object until narrowed
        limit: object = unpacked[1]  # pyright: ignore[reportUnknownVariableType] -- wire tuple elements are object until narrowed
        raw_args: object = unpacked[2]  # pyright: ignore[reportUnknownVariableType] -- wire tuple elements are object until narrowed
        if (
            not isinstance(call, str)
            or not isinstance(limit, int | float)
            or not isinstance(raw_args, tuple)
        ):
            raise RuntimeError("malformed replica request")
        args = tuple(item for item in raw_args)  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType] -- wire tuples have unknown element types until copied
        faulthandler.dump_traceback_later(limit, exit=True)
        try:
            connection, value = _serve(connection, call, args)  # pyright: ignore[reportUnknownArgumentType] -- copied wire arguments are object tuples
            answer: tuple[object, ...] = ("ok", value)
        except Exception as error:  # noqa: BLE001 -- the parent raises the reported failure
            answer = ("error", type(error).__name__, str(error))
        finally:
            faulthandler.cancel_dump_traceback_later()
        _write(reply, answer)


if __name__ == "__main__":
    main(int(sys.argv[1]), int(sys.argv[2]))
