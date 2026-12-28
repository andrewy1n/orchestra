from __future__ import annotations

import os
import socket

import uvicorn

from dashboard.dev.errors import DashboardDevError
from dashboard.dev.prepare import frontend_root, worktree_root
from dashboard.dev.store import isolate_store_environment
from orchestra.tools.cli_tool import CliTool
from orchestra.tools.errors import ToolError


def bind_port(host: str, port: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
        try:
            sock.bind((host, port))
        except OSError as error:
            raise DashboardDevError(f"cannot bind {host}:{port}: {error}") from error


def serve_api() -> None:
    isolate_store_environment()
    host = os.environ.get("ORCHESTRA_DEV_HOST", "127.0.0.1")
    port = _required_port()
    bind_port(host, port)
    worktree = worktree_root()
    uvicorn.run(
        "dashboard.dev.app:create_preview_app",
        factory=True,
        host=host,
        port=port,
        reload=True,
        reload_dirs=[
            str(worktree / "dashboard" / "backend"),
            str(worktree / "dashboard" / "dev"),
        ],
        proxy_headers=False,
    )


def serve_web() -> None:
    owner = os.environ.get("ORCHESTRA_PROCESS_OWNER")
    isolate_store_environment()
    host = os.environ.get("ORCHESTRA_DEV_HOST", "127.0.0.1")
    port = _required_port()
    bind_port(host, port)
    target = os.environ.get("DASHBOARD_API_TARGET") or os.environ.get(
        "ORCHESTRA_DEV_SERVICE_API_URL"
    )
    if not target:
        raise DashboardDevError("preview proxy target is missing")
    frontend = frontend_root()
    vite = frontend / "node_modules" / ".bin" / "vite"
    if not vite.is_file():
        raise DashboardDevError("frontend dependencies are missing")
    env = dict(os.environ)
    env["DASHBOARD_API_TARGET"] = target.rstrip("/")
    if owner:
        env["ORCHESTRA_PROCESS_OWNER"] = owner
    os.chdir(frontend)
    try:
        CliTool(frontend).replace_process(
            [
                str(vite),
                "--host",
                host,
                "--port",
                str(port),
                "--strictPort",
            ],
            env=env,
        )
    except ToolError as error:
        raise DashboardDevError(str(error)) from error


def _required_port() -> int:
    raw = os.environ.get("ORCHESTRA_DEV_PORT")
    if raw is None or not raw.isdigit():
        raise DashboardDevError("ORCHESTRA_DEV_PORT is required")
    return int(raw)
