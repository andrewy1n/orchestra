"""Authorize dashboard merge actions and launch the delivery command."""

from __future__ import annotations

import ipaddress
import os
import sys
from pathlib import Path
from tempfile import TemporaryFile
from urllib.parse import urlsplit

from fastapi import Request

from dashboard.backend.server.schemas import PhaseMergeRequest, PhaseMergeResponse
from dashboard.backend.server.service import WriteError
from orchestra.canon.project import CANON_STORE_ENV, Project
from orchestra.canon.workspace import ORCHESTRA_STORE_ENV
from orchestra.config.dashboard_config import merge_users
from orchestra.config.project_config import ProjectConfigError
from orchestra.tools import CliTool, Git, ToolError


def _loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return host is not None and ipaddress.ip_address(host).is_loopback
    # nosemgrep: orchestra.fail-loud-except -- a host that is not an IP address is not loopback, so deny
    except ValueError:
        return False


def authorize(request: Request, root: Path) -> bool:
    headers = request.headers
    host = headers.get("host", "")
    try:
        authority = urlsplit(f"//{host}")
        local_host = _loopback(authority.hostname)
    # nosemgrep: orchestra.fail-loud-except -- an unparsable Host header is refused
    except ValueError:
        return False
    forwarded = any(name == "forwarded" or name.startswith("x-forwarded-") for name in headers)
    proxied = forwarded or not local_host or "tailscale-user-login" in headers
    local_peer = request.client is not None and _loopback(request.client.host)
    if not local_peer:
        return False
    scheme = "https" if proxied else request.url.scheme
    if headers.getlist("origin") != [f"{scheme}://{host}"]:
        return False
    content_types = headers.getlist("content-type")
    if (
        len(content_types) != 1
        or content_types[0].split(";", 1)[0].strip().lower() != "application/json"
    ):
        raise WriteError("merge action requires application/json", 415)
    if not proxied:
        return True
    logins = headers.getlist("tailscale-user-login")
    if len(logins) != 1:
        return False
    try:
        return logins[0] in merge_users(Git(root).primary_checkout())
    except (ProjectConfigError, ToolError) as error:
        raise WriteError(str(error), 500) from error


def merge_command(root: Path, body: PhaseMergeRequest) -> list[str]:
    command = [
        sys.executable,
        "-m",
        "orchestra.cli",
        "deliver",
        "merge",
        "--cwd",
        str(root),
        "--head",
        body.head,
    ]
    if body.action == "cancel":
        command.append("--cancel")
    command.extend(("--", body.phase))
    if os.environ.get("INVOCATION_ID"):
        # A scope stays active for the deliver worker after the command exits.
        return ["systemd-run", "--user", "--collect", "--scope", "--quiet", "--", *command]
    return command


def start_merge(project: Project, body: PhaseMergeRequest) -> PhaseMergeResponse:
    root = project.project_root
    env = dict(os.environ)
    env.pop(ORCHESTRA_STORE_ENV, None)
    env[CANON_STORE_ENV] = str(project.store_path)
    try:
        with TemporaryFile() as output:
            process = CliTool(root).start_process(merge_command(root, body), env=env, stdout=output)
            status = process.wait()
            if status:
                output.seek(0)
                message = output.read().decode(errors="replace").strip()
                raise WriteError(message or f"merge command exited with status {status}", 409)
    except (OSError, ToolError) as error:
        raise WriteError(str(error), 503) from error
    return PhaseMergeResponse(ok=True)
