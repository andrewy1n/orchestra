"""Workspace snapshot, ideas, product, architecture and hub routes."""

from __future__ import annotations

from asyncio import to_thread

from fastapi import FastAPI, Query, Request
from pydantic import TypeAdapter, ValidationError

from dashboard.backend.server import schemas
from dashboard.backend.server.errors import ERRORS, SERVER_ERROR
from dashboard.backend.server.merge_action import authorize
from dashboard.backend.server.service import Reader, WriteError
from orchestra.composer.architecture import SCOPE_KINDS, Scope, UnknownScopeError


async def _json_body(request: Request) -> dict[str, object]:
    content_types = request.headers.getlist("content-type")
    if (
        len(content_types) != 1
        or content_types[0].split(";", 1)[0].strip().lower() != "application/json"
    ):
        raise WriteError("the request must be application/json", 415)
    try:
        value = await request.json()
    except ValueError as exc:
        raise WriteError("the request body is not JSON", 400) from exc
    if not isinstance(value, dict):
        raise WriteError("JSON body must be an object", 400)
    return TypeAdapter(dict[str, object]).validate_python(value)


async def _authorize_write(request: Request, reader: Reader, action: str) -> None:
    if not await to_thread(authorize, request, reader.target.project_root):
        raise WriteError(f"{action} origin or Tailscale login is forbidden", 403)


def register_work_routes(app: FastAPI, reader: Reader) -> None:
    @app.get("/api/snapshot", response_model=schemas.SnapshotResponse, responses=ERRORS)
    def snapshot() -> schemas.SnapshotResponse:
        return reader.snapshot()

    @app.get("/api/areas", response_model=schemas.AreasResponse, responses=ERRORS)
    def areas() -> schemas.AreasResponse:
        return reader.areas()

    @app.get("/api/ideas", response_model=schemas.IdeasResponse, responses=ERRORS)
    def ideas() -> schemas.IdeasResponse:
        return reader.ideas()

    @app.post(
        "/api/ideas",
        response_model=schemas.IdeaDetail,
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
                    "application/json": {"schema": schemas.IdeaCreateRequest.model_json_schema()}
                },
            },
        },
    )
    async def create_idea(request: Request) -> schemas.IdeaDetail:
        await _authorize_write(request, reader, "idea")
        try:
            body = schemas.IdeaCreateRequest.model_validate(await request.json())
        except (ValidationError, ValueError) as exc:
            raise WriteError("invalid idea JSON", 400) from exc
        return await to_thread(
            reader.create_idea,
            body.title,
            (body.area or "").strip() or None,
            body.problem,
            body.success,
            body.question,
        )

    @app.get("/api/product", response_model=schemas.ProductResponse, responses=ERRORS)
    def product() -> schemas.ProductResponse:
        return reader.product()

    @app.get("/api/architecture", response_model=schemas.ArchitectureResponse, responses=ERRORS)
    def architecture(
        area: str | None = Query(None),
        component: str | None = Query(None),
        interface: str | None = Query(None),
        revision: str = Query(""),
    ) -> schemas.ArchitectureResponse:
        given = [
            Scope(kind, name)
            for kind, name in zip(SCOPE_KINDS, (area, component, interface), strict=True)
            if name is not None
        ]
        if len(given) > 1:
            raise WriteError("use at most one of area, component, interface", 400)
        try:
            return reader.architecture(given[0] if given else None, revision)
        except UnknownScopeError as exc:
            raise WriteError(str(exc), 404) from exc

    @app.get("/api/hub", response_model=schemas.HubResponse, responses=ERRORS)
    def hub() -> schemas.HubResponse:
        return reader.hub()

    @app.get("/api/ideas/{subject}", response_model=schemas.IdeaDetail, responses=ERRORS)
    def idea(subject: str) -> schemas.IdeaDetail:
        return reader.idea(subject)

    @app.post(
        "/api/ideas/{subject}/dismiss",
        response_model=schemas.OkResponse,
        responses={
            **ERRORS,
            403: {"model": schemas.ErrorBody},
            415: {"model": schemas.ErrorBody},
        },
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/json": {"schema": schemas.IdeaDismissRequest.model_json_schema()}
                },
            },
        },
    )
    async def dismiss_idea(subject: str, request: Request) -> schemas.OkResponse:
        await _authorize_write(request, reader, "idea")
        try:
            body = schemas.IdeaDismissRequest.model_validate(await _json_body(request))
        except ValidationError as exc:
            raise WriteError("invalid dismissal JSON", 400) from exc
        return reader.dismiss_idea(
            subject, body.reason.strip(), (body.replaced_by or "").strip() or None
        )

    @app.post(
        "/api/ideas/{subject}/edit",
        response_model=schemas.IdeaDetail,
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
                    "application/json": {"schema": schemas.IdeaEditRequest.model_json_schema()}
                },
            },
        },
    )
    async def edit_idea(subject: str, request: Request) -> schemas.IdeaDetail:
        await _authorize_write(request, reader, "idea")
        try:
            body = schemas.IdeaEditRequest.model_validate(await request.json())
        except (ValidationError, ValueError) as exc:
            raise WriteError("invalid idea JSON", 400) from exc
        return await to_thread(
            reader.edit_idea,
            subject,
            body.title,
            body.area,
            body.problem,
            body.success,
            body.question,
            body.revision,
        )
