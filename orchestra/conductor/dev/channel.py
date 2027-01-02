"""Job-scoped Unix socket protocol for parent-owned preview operations."""

from __future__ import annotations

import json
import os
import select
import socket
import struct
import sys
import threading
from collections.abc import Callable, Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import TypeGuard

from orchestra.canon.types import JsonObject, JsonValue
from orchestra.tools.cli_tool import descends_from, process_parent
from orchestra.tools.errors import OrchestraError

CLIENT_ENV = "ORCHESTRA_DEV_CLIENT"
SOCKET_ENV = "ORCHESTRA_DEV_SOCKET"
_ALLOWED_OPS = frozenset({"up", "status", "logs", "reset", "down"})
_ALLOWED_KEYS = frozenset({"op", "service"})
_MAX_REQUEST = 4096
_CREDENTIALS = struct.Struct("3i")
_REQUEST_WAIT = 10.0

Handler = Callable[[str, str | None], JsonObject]


class ChannelError(OrchestraError, ValueError):
    """A preview request is not authorized or is malformed."""


def issue_client(directory: Path, socket_path: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    client = directory / "orchestra-dev-client"
    client.write_text(_client_source(socket_path), encoding="utf-8")
    client.chmod(0o700)
    return client


def parse_request(raw: bytes) -> tuple[str, str | None]:
    if len(raw) > _MAX_REQUEST:
        raise ChannelError("request is too large")
    try:
        loaded: object = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise ChannelError("request must be JSON") from error
    parsed = _json_object(loaded)
    if parsed is None:
        raise ChannelError("request must be a JSON object")
    extra = [key for key in parsed if key not in _ALLOWED_KEYS]
    if extra:
        raise ChannelError("request contains unauthorized fields")
    op = parsed.get("op")
    if not isinstance(op, str) or op not in _ALLOWED_OPS:
        raise ChannelError("unsupported preview operation")
    service = parsed.get("service")
    if service is None:
        return op, None
    if op != "logs" or not isinstance(service, str) or not service or "/" in service:
        raise ChannelError("unsupported preview operation")
    return op, service


class JobPeers:
    """The one launched job process whose descendants may use a preview channel."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._root: tuple[int, int] | None = None

    @contextmanager
    def launching(self) -> Generator[Callable[[int], None]]:
        with self._lock:
            self._root = None
            yield self._bind

    def _bind(self, pid: int) -> None:
        found = process_parent(pid)
        self._root = None if found is None else (pid, found[1])

    def finished(self) -> None:
        with self._lock:
            self._root = None

    def allows(self, conn: socket.socket) -> bool:
        option = getattr(socket, "SO_PEERCRED", None)
        if option is None:
            return False
        raw = conn.getsockopt(socket.SOL_SOCKET, option, _CREDENTIALS.size)
        pid, uid, _gid = _CREDENTIALS.unpack(raw)
        if uid != os.getuid():
            return False
        with self._lock:
            root = self._root
        return root is not None and descends_from(pid, *root)


class JobChannel:
    def __init__(self, socket_path: Path, peers: JobPeers, handler: Handler) -> None:
        self._socket_path = socket_path
        self._peers = peers
        self._handler = handler
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._server: socket.socket | None = None

    def start(self) -> None:
        if self._socket_path.exists():
            self._socket_path.unlink()
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(self._socket_path))
        os.chmod(self._socket_path, 0o600)
        server.listen(8)
        server.settimeout(0.2)
        self._server = server
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._stop.set()
        self._peers.finished()
        if self._thread is not None:
            self._thread.join(timeout=2)
        if self._server is not None:
            self._server.close()
        self._socket_path.unlink(missing_ok=True)

    def _serve(self) -> None:
        server = self._server
        if server is None:
            return
        while not self._stop.is_set():
            ready, _unused_write, _unused_error = select.select([server], [], [], 0.2)
            if self._stop.is_set():
                return
            if not ready:
                continue
            try:
                conn, _addr = server.accept()
                with conn:
                    self._handle(conn)
            except OSError as error:
                print(f"warning: preview channel request failed: {error}", file=sys.stderr)

    def _handle(self, conn: socket.socket) -> None:
        conn.settimeout(_REQUEST_WAIT)
        try:
            if not self._peers.allows(conn):
                raise ChannelError("request is not authorized for this job")
            raw = _read_request(conn)
            op, service = parse_request(raw)
            payload = self._handler(op, service)
        except ChannelError as error:
            reply = {"ok": False, "error": str(error)}
        except OrchestraError as error:
            reply = {"ok": False, "error": str(error)}
        except (OSError, TimeoutError, ValueError) as error:
            reply = {"ok": False, "error": str(error)}
        else:
            reply = payload
        conn.sendall((json.dumps(reply) + "\n").encode("utf-8"))


def request(socket_path: Path, op: str, service: str | None = None) -> JsonObject:
    payload: dict[str, JsonValue] = {"op": op}
    if service is not None:
        payload["service"] = service
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(1800)
        conn.connect(str(socket_path))
        conn.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        raw = _read_reply(conn)
    loaded: object = json.loads(raw.decode("utf-8"))
    parsed = _json_object(loaded)
    if parsed is None:
        raise ChannelError("parent returned a non-object response")
    return parsed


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


def _read_request(conn: socket.socket) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while True:
        piece = conn.recv(1024)
        if not piece:
            break
        chunks.append(piece)
        total += len(piece)
        if total > _MAX_REQUEST:
            raise ChannelError("request is too large")
        if b"\n" in piece:
            break
    return b"".join(chunks).split(b"\n", 1)[0]


def _read_reply(conn: socket.socket) -> bytes:
    chunks: list[bytes] = []
    while True:
        piece = conn.recv(4096)
        if not piece:
            break
        chunks.append(piece)
        if b"\n" in piece:
            break
    return b"".join(chunks).split(b"\n", 1)[0]


def _client_source(socket_path: Path) -> str:
    allowed = ", ".join(repr(item) for item in sorted(_ALLOWED_OPS))
    return f"""#!{sys.executable} -I
import json
import socket
import sys

SOCKET = {str(socket_path)!r}
ALLOWED = {{{allowed}}}

def fail(message):
    sys.stderr.write(message + "\\n")
    raise SystemExit(2)

def main():
    args = sys.argv[1:]
    if not args or args[0] not in ALLOWED:
        fail("usage: orchestra-dev-client up|status|logs|reset|down")
    op = args[0]
    service = None
    if op == "logs":
        if len(args) > 2:
            fail("logs accepts at most one service name")
        if len(args) == 2:
            service = args[1]
            if not service or "/" in service or service.startswith("-"):
                fail("invalid service name")
    elif len(args) != 1:
        fail("this client accepts no extra arguments")
    payload = {{"op": op}}
    if service is not None:
        payload["service"] = service
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(1800)
        conn.connect(SOCKET)
        try:
            conn.sendall((json.dumps(payload) + "\\n").encode("utf-8"))
        # nosemgrep: orchestra.fail-loud-except -- the server replied and closed early; read the reply
        except BrokenPipeError:
            pass
        chunks = []
        while True:
            piece = conn.recv(4096)
            if not piece:
                break
            chunks.append(piece)
            if b"\\n" in piece:
                break
    raw = b"".join(chunks).split(b"\\n", 1)[0]
    reply = json.loads(raw.decode("utf-8"))
    sys.stdout.write(json.dumps(reply) + "\\n")
    raise SystemExit(0 if reply.get("ok") is True else 1)

if __name__ == "__main__":
    main()
"""


def prompt_text(client: Path) -> str:
    return (
        "A disposable preview for this job is available through the parent-issued "
        f"`ORCHESTRA_DEV_CLIENT` executable at `{client}`. "
        "Run `$ORCHESTRA_DEV_CLIENT up`, `status`, `logs`, `reset` or `down`. "
        "The parent binds those operations to this job and worktree. "
        "Do not pass paths, environment, commands or another environment identity."
    )


def env_for(client: Path, socket_path: Path) -> Mapping[str, str]:
    return {CLIENT_ENV: str(client), SOCKET_ENV: str(socket_path)}
