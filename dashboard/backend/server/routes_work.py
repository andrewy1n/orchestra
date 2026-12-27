"""Workspace snapshot, product, architecture, hub, and backlog routes."""

from __future__ import annotations

from fastapi import FastAPI, Query, Request
from pydantic import TypeAdapter

from dashboard.backend.server import schemas
from dashboard.backend.server.errors import ERRORS
from dashboard.backend.server.service import Reader, WriteError
from orchestra.composer.architecture import SCOPE_KINDS, Scope, UnknownScopeError


def _json_object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise WriteError("JSON body must be an object", 400)
    return TypeAdapter(dict[str, object]).validate_python(value)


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

    @app.get("/api/backlog", response_model=schemas.BacklogResponse, responses=ERRORS)
    def backlog(effort: str = Query(...), id: str = Query(...)) -> schemas.BacklogResponse:
        return reader.backlog(effort, id)

    @app.post("/api/backlog", response_model=schemas.OkResponse, responses=ERRORS)
    async def write_backlog(request: Request) -> schemas.OkResponse:
        body = _json_object(await request.json())
        return reader.write_backlog(body)
