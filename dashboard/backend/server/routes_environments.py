"""Passive environment discovery, scoped logs, and guarded phase actions."""

from __future__ import annotations

import ipaddress
from asyncio import to_thread
from urllib.parse import urlsplit

from fastapi import FastAPI, Query, Request
from pydantic import ValidationError

from dashboard.backend.environments import environment_logs, list_environments, run_action
from dashboard.backend.server import schemas
from dashboard.backend.server.errors import ERRORS, SERVER_ERROR
from dashboard.backend.server.service import WriteError
from orchestra.canon.project import Project

_PROXY_PREFIXES = ("x-forwarded-", "x-real-ip", "forwarded")
_PROXY_NAMES = frozenset(
    {
        "forwarded",
        "tailscale-user-login",
        "tailscale-user-name",
        "tailscale-user-profile-pic",
        "tailscale-headers-info",
    }
)


def register_environment_routes(app: FastAPI, target: Project, *, controls: bool) -> None:
    @app.get(
        "/api/environments",
        response_model=schemas.EnvironmentsResponse,
        responses={**ERRORS, **SERVER_ERROR, 403: {"model": schemas.ErrorBody}},
    )
    async def environments(request: Request) -> schemas.EnvironmentsResponse:
        _authorize(request, write=False)
        payload = await to_thread(list_environments, target)
        return schemas.EnvironmentsResponse.model_validate(payload)

    @app.get(
        "/api/environments/{environment_id}/logs",
        response_model=schemas.EnvironmentLogsResponse,
        responses={
            **ERRORS,
            **SERVER_ERROR,
            403: {"model": schemas.ErrorBody},
        },
    )
    async def logs(
        request: Request,
        environment_id: str,
        service: str | None = Query(None),
    ) -> schemas.EnvironmentLogsResponse:
        _authorize(request, write=False)
        payload = await to_thread(environment_logs, target, environment_id, service)
        return schemas.EnvironmentLogsResponse.model_validate(payload)

    @app.post(
        "/api/environments/{environment_id}/actions",
        response_model=schemas.EnvironmentActionResponse,
        responses={
            **ERRORS,
            **SERVER_ERROR,
            403: {"model": schemas.ErrorBody},
            415: {"model": schemas.ErrorBody},
        },
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/json": {
                        "schema": schemas.EnvironmentActionRequest.model_json_schema()
                    }
                },
            },
        },
    )
    async def actions(request: Request, environment_id: str) -> schemas.EnvironmentActionResponse:
        _authorize(request, write=True)
        try:
            body = schemas.EnvironmentActionRequest.model_validate(await request.json())
        except (ValidationError, ValueError) as exc:
            raise WriteError("invalid environment action JSON", 400) from exc
        extra = set(body.model_dump()) - {
            "action",
            "generation",
            "policy_revision",
            "confirm",
        }
        if extra:
            raise WriteError("environment action rejects extra fields", 400)
        payload = await to_thread(
            run_action,
            target,
            environment_id,
            action=body.action,
            generation=body.generation,
            policy_revision=body.policy_revision,
            confirm=body.confirm,
            controls=controls,
        )
        return schemas.EnvironmentActionResponse.model_validate(payload)


def _authorize(request: Request, *, write: bool) -> None:
    headers = request.headers
    if request.client is None or not _loopback(request.client.host):
        raise WriteError("environment access is forbidden", 403)
    host_values = headers.getlist("host")
    if len(host_values) != 1:
        raise WriteError("environment access is forbidden", 403)
    host = host_values[0]
    try:
        authority = urlsplit(f"//{host}")
    except ValueError as error:
        raise WriteError("environment access is forbidden", 403) from error
    if not _loopback(authority.hostname):
        raise WriteError("environment access is forbidden", 403)
    for name in headers:
        lowered = name.lower()
        if lowered in _PROXY_NAMES or lowered.startswith(_PROXY_PREFIXES):
            raise WriteError("environment access is forbidden", 403)
    if write:
        origins = headers.getlist("origin")
        expected = f"{request.url.scheme}://{host}"
        if origins != [expected]:
            raise WriteError("environment access is forbidden", 403)
        content_types = headers.getlist("content-type")
        if (
            len(content_types) != 1
            or content_types[0].split(";", 1)[0].strip().lower() != "application/json"
        ):
            raise WriteError("environment action requires application/json", 415)
        return
    sites = headers.getlist("sec-fetch-site")
    if sites != ["same-origin"]:
        raise WriteError("environment access is forbidden", 403)
    origins = headers.getlist("origin")
    if origins:
        expected = f"{request.url.scheme}://{host}"
        if origins != [expected]:
            raise WriteError("environment access is forbidden", 403)


def _loopback(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return host is not None and ipaddress.ip_address(host).is_loopback
    # nosemgrep: orchestra.fail-loud-except -- a host that is not an IP address is not loopback, so deny
    except ValueError:
        return False
