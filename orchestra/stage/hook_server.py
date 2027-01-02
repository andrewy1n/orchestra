"""Resident server for `hook-stop`: answers stop hooks with the validation modules already imported."""

from __future__ import annotations

import contextlib
import fcntl
import importlib
import io
import json
import os
import socket
import sys
import threading
import time
import traceback
from collections.abc import Generator
from pathlib import Path
from types import ModuleType

from orchestra.stage import hook_client


def _read_request(connection: socket.socket) -> dict[str, object]:
    chunks: list[bytes] = []
    size = 0
    while True:
        block = connection.recv(1 << 16)
        if not block:
            break
        size += len(block)
        if size > hook_client.MAX_MESSAGE_BYTES:
            raise ValueError("request is too large")
        chunks.append(block)
    request = json.loads(b"".join(chunks))
    if not isinstance(request, dict):
        raise ValueError("request is not an object")
    return {str(key): value for key, value in request.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]  # JSON object keys are strings


_ONE_REQUEST = threading.Lock()


@contextlib.contextmanager
def _client_process(env: dict[str, str], cwd: str) -> Generator[None]:
    """Run as the client process. The swap is process-wide, so one request may hold it at a time."""
    if not _ONE_REQUEST.acquire(blocking=False):
        raise RuntimeError("the hook server runs one request at a time")
    saved_env = dict(os.environ)
    saved_cwd = os.getcwd()
    try:
        os.chdir(cwd)
        os.environ.clear()
        os.environ.update(env)
        yield
    finally:
        os.environ.clear()
        os.environ.update(saved_env)
        os.chdir(saved_cwd)
        _ONE_REQUEST.release()


def _string_map(value: object) -> dict[str, str]:
    if not isinstance(value, dict):
        raise ValueError("env is not an object")
    found: dict[str, str] = {}
    for key, item in value.items():  # pyright: ignore[reportUnknownVariableType]  # JSON object keys and values are checked below
        if not isinstance(key, str) or not isinstance(item, str):
            raise ValueError("env holds a value that is not text")
        found[key] = item
    return found


def _hooks() -> ModuleType:
    return importlib.import_module("orchestra.stage.hooks")


def _run(request: dict[str, object]) -> dict[str, object]:
    hooks = _hooks()
    command, flag, text, cwd = (
        request.get("command"),
        request.get("flag"),
        request.get("stdin"),
        request.get("cwd"),
    )
    if (
        command != "hook-stop"
        or flag not in ("--claude", "--cursor")
        or not isinstance(text, str)
        or not isinstance(cwd, str)
    ):
        raise ValueError("request is not a hook-stop call")
    env = _string_map(request.get("env"))
    stdout, stderr = io.StringIO(), io.StringIO()
    code = 1
    with (
        _client_process(env, cwd),
        contextlib.redirect_stdout(stdout),
        contextlib.redirect_stderr(stderr),
    ):
        try:
            code = hooks.run("hook-stop", flag, io.StringIO(text))
        except SystemExit as stop:
            code = stop.code if isinstance(stop.code, int) else 1
        except Exception:  # noqa: BLE001 -- the traceback goes back to the client
            traceback.print_exc()
    return {"stdout": stdout.getvalue(), "stderr": stderr.getvalue(), "exit": code}


def _handle(connection: socket.socket) -> bool:
    """Answer one request. Return True when the server should stop."""
    try:
        request = _read_request(connection)
        op = request.get("op")
        if op == "ping":
            reply: dict[str, object] = {"ok": True}
        elif op == "shutdown":
            reply = {"ok": True}
        elif op == "run":
            reply = _run(request)
        else:
            raise ValueError(f"unknown operation {op!r}")
    except (ValueError, OSError) as error:
        reply = {"stdout": "", "stderr": f"hook server: {error}\n", "exit": 2}
        op = None
    # nosemgrep: orchestra.fail-loud-suppress -- the client left, so there is nobody to tell
    with contextlib.suppress(OSError):
        connection.sendall(json.dumps(reply).encode())
    return op == "shutdown"


def _bind(path: Path) -> socket.socket:
    """Take over `path`. A lock makes the live-server check and the bind one step, so a server
    that has bound but not yet listened is never mistaken for a stale socket."""
    hook_client.private_directory(path.parent)
    with path.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if hook_client.exchange(path, {"op": "ping"}, 5.0) is not None:
            raise SystemExit(0)
        path.unlink(missing_ok=True)
        listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            listener.bind(str(path))
            path.chmod(0o600)
            listener.listen(8)
        except OSError:
            listener.close()
            raise
        return listener


def serve(path: Path, idle_seconds: float = hook_client.IDLE_SECONDS) -> int:
    listener = _bind(path)
    own = path.stat().st_ino
    from orchestra.canon.validation import supports_incremental_rules

    _hooks()
    supports_incremental_rules()
    listener.settimeout(1.0)
    last = time.monotonic()
    try:
        while True:
            try:
                connection, _ = listener.accept()
            except TimeoutError:
                if time.monotonic() - last > idle_seconds:
                    return 0
                continue
            with connection:
                connection.settimeout(hook_client.REQUEST_TIMEOUT_SECONDS)
                if _handle(connection):
                    return 0
            last = time.monotonic()
    finally:
        listener.close()
        with path.with_suffix(".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if path.exists() and path.stat().st_ino == own:
                path.unlink()


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print("usage: python -m orchestra.stage.hook_server SOCKET", file=sys.stderr)
        return 2
    return serve(Path(argv[0]))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
