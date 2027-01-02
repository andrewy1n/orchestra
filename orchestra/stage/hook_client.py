"""Run `hook-stop` through a resident server that keeps the validation modules imported.

This module imports only the standard library and `orchestra.tools.errors` at load time.
A stop hook that starts a fresh interpreter and imports the whole validation stack takes
longer than the hook budget.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import sys
import tempfile
import time
from pathlib import Path

from orchestra.tools.errors import OrchestraError

SERVER_ENV = "ORCHESTRA_HOOK_SERVER"
SERVER_OFF = "off"
IDLE_SECONDS = 3600.0
START_WAIT_SECONDS = 20.0
REQUEST_TIMEOUT_SECONDS = 120.0
MAX_MESSAGE_BYTES = 64 * 1024 * 1024
_HOOK_FLAGS = {"--claude": "--claude", "--cursor": "--cursor"}
_PACKAGE_ROOT = Path(__file__).resolve().parents[1]


class HookServerError(OrchestraError):
    """The resident server could not be reached, started or answered."""


def enabled() -> bool:
    return os.environ.get(SERVER_ENV, "") != SERVER_OFF


def state_dir() -> Path:
    directory = os.environ.get("ORCHESTRA_BASELINE_DIR")
    return Path(directory) if directory else Path(tempfile.gettempdir()) / "orchestra-baselines"


def _source_files() -> list[str]:
    found: list[str] = []
    stack = [str(_PACKAGE_ROOT)]
    while stack:
        with os.scandir(stack.pop()) as entries:
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name != "__pycache__":
                        stack.append(entry.path)
                elif entry.name.endswith(".py"):
                    found.append(entry.path)
    return sorted(found)


def code_fingerprint() -> str:
    """Hash the package sources and the interpreter, so any code change starts a new server."""
    digest = hashlib.sha256()
    digest.update(f"{sys.version}\0{sys.executable}\0{_PACKAGE_ROOT}\0".encode())
    for path in _source_files():
        digest.update(os.fsencode(os.path.relpath(path, _PACKAGE_ROOT)))
        digest.update(b"\0")
        with open(path, "rb") as stream:
            digest.update(stream.read())
    return digest.hexdigest()[:16]


def socket_path() -> Path:
    """Return a short per-user socket path. The state directory and the code pick the server."""
    name = hashlib.sha256(f"{state_dir()}\0{code_fingerprint()}".encode()).hexdigest()[:16]
    return Path(tempfile.gettempdir()) / f"orchestra-hooks-{os.getuid()}" / f"{name}.sock"


def private_directory(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    if path.stat().st_uid != os.getuid():
        raise HookServerError(f"{path} belongs to another user")
    if path.stat().st_mode & 0o077:
        path.chmod(0o700)


def exchange(path: Path, payload: dict[str, object], timeout: float) -> dict[str, object] | None:
    """Send one request and return the reply, or None when no server listens at `path`."""
    connection = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    connection.settimeout(timeout)
    try:
        try:
            connection.connect(str(path))
        # nosemgrep: orchestra.fail-loud-except -- None means no server listens; the caller starts one
        except FileNotFoundError:
            return None
        # nosemgrep: orchestra.fail-loud-except -- None means no server listens; the caller starts one
        except ConnectionRefusedError:
            return None
        connection.sendall(json.dumps(payload).encode() + b"\n")
        connection.shutdown(socket.SHUT_WR)
        chunks: list[bytes] = []
        size = 0
        while True:
            block = connection.recv(1 << 16)
            if not block:
                break
            size += len(block)
            if size > MAX_MESSAGE_BYTES:
                raise HookServerError("reply from the hook server is too large")
            chunks.append(block)
    except OSError as error:
        raise HookServerError(f"hook server request failed: {error}") from error
    finally:
        connection.close()
    try:
        reply = json.loads(b"".join(chunks))
    except ValueError as error:
        raise HookServerError(f"hook server sent an unreadable reply: {error}") from error
    if not isinstance(reply, dict):
        raise HookServerError("hook server sent a reply that is not an object")
    return {str(key): value for key, value in reply.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]  # JSON object keys are strings


def ensure_server() -> Path:
    """Return the socket of a running server for this code, starting one when none runs."""
    path = socket_path()
    if exchange(path, {"op": "ping"}, REQUEST_TIMEOUT_SECONDS) is not None:
        return path
    private_directory(path.parent)
    from orchestra.tools.cli_tool import CliTool

    log = path.with_suffix(".log")
    with log.open("ab") as stream:
        process = CliTool(Path.cwd()).start_process(
            [sys.executable, "-m", "orchestra.stage.hook_server", str(path)],
            env=dict(os.environ),
            stdout=stream,
            stderr=stream,
        )
    deadline = time.monotonic() + START_WAIT_SECONDS
    while time.monotonic() < deadline:
        if exchange(path, {"op": "ping"}, REQUEST_TIMEOUT_SECONDS) is not None:
            return path
        if process.returncode is not None:
            raise HookServerError(f"hook server exited with code {process.returncode}; see {log}")
        time.sleep(0.02)
    raise HookServerError(f"hook server did not start within {START_WAIT_SECONDS:.0f} s; see {log}")


def shutdown_server() -> bool:
    """Ask the running server for this code to exit. Return False when none runs."""
    return exchange(socket_path(), {"op": "shutdown"}, REQUEST_TIMEOUT_SECONDS) is not None


def _blocked(flag: str, message: str) -> str:
    text = f"Session-end store check failed:\n\n{message}"
    if flag == "--claude":
        return json.dumps({"decision": "block", "reason": text})
    return json.dumps({"followup_message": text})


def run(argv: list[str]) -> int | None:
    """Answer `hook-stop` from the resident server.

    `hook-stop --claude` and `hook-stop --cursor` are the host calls. A bare `hook-stop` means
    `--cursor`, as it does for the argument parser. Return None when the operator set
    ORCHESTRA_HOOK_SERVER=off, or when `argv` has any other shape. The caller then hands that
    shape to the argument parser, which rejects it with a usage error and runs no hook. A server
    that cannot answer blocks the stop with the reason. The call never falls back to a slow
    in-process run.
    """
    if not enabled() or argv[:1] != ["hook-stop"] or len(argv) > 2:
        return None
    flag = _HOOK_FLAGS.get(argv[1]) if len(argv) == 2 else "--cursor"
    if flag is None:
        return None
    text = sys.stdin.read()
    payload: dict[str, object] = {
        "op": "run",
        "command": "hook-stop",
        "flag": flag,
        "stdin": text,
        "cwd": os.getcwd(),
        "env": dict(os.environ),
    }
    try:
        path = socket_path()
        reply = exchange(path, payload, REQUEST_TIMEOUT_SECONDS)
        if reply is None:
            reply = exchange(ensure_server(), payload, REQUEST_TIMEOUT_SECONDS)
        if reply is None:
            raise HookServerError("hook server stopped before it answered")
    except HookServerError as error:
        print(_blocked(flag, f"hook server unavailable: {error}"))
        return 0
    output = reply.get("stdout")
    errors = reply.get("stderr")
    code = reply.get("exit")
    if not isinstance(output, str) or not isinstance(errors, str) or not isinstance(code, int):
        print(_blocked(flag, "hook server sent an incomplete reply"))
        return 0
    sys.stdout.write(output)
    sys.stderr.write(errors)
    return code
