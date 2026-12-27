"""FastAPI application factory for the web dashboard launcher.

Serves the Vite production build from ``dashboard/frontend/dist`` at ``/``
when it exists.
"""

from asyncio import sleep, to_thread
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from time import monotonic

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import TypeAdapter, ValidationError
from starlette.datastructures import MutableHeaders
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Message, Receive, Send
from starlette.types import Scope as ASGIScope

from dashboard.backend.artifact import SANDBOX_HEADERS, ArtifactNotFound
from dashboard.backend.server import schemas
from dashboard.backend.server.merge_action import authorize, start_merge
from dashboard.backend.server.service import (
    Reader,
    WriteError,
    no_pull_requests,
    pull_requests_off,
)
from dashboard.backend.shipped import ListingState
from orchestra.canon.errors import RecordShapeError as CanonShapeError
from orchestra.canon.project import Project
from orchestra.canon.registry import RegistryError
from orchestra.composer.architecture import SCOPE_KINDS, Scope, UnknownScopeError
from orchestra.conductor.agents.telemetry import TelemetryError
from orchestra.tuner.evidence.record_facts import RecordShapeError
from orchestra.views.read import artifacts, store
from orchestra.views.read.pull_requests import PullRequestListing

DIST = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
MISSING_BUILD = (
    "No web build at dashboard/frontend/dist. Run `npm run build` in dashboard/frontend."
)


ERRORS: dict[int | str, dict[str, object]] = {
    400: {"model": schemas.ErrorBody},
    404: {"model": schemas.ErrorBody},
    409: {"model": schemas.ErrorBody},
}
SERVER_ERROR: dict[int | str, dict[str, object]] = {500: {"model": schemas.ErrorBody}}
ARTIFACT_CONTENT_PATH = "/api/artifacts/content"
MEDIA_PATH = "/api/phase/review/media"


DASHBOARD_CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; frame-src 'self'; "
    "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'"
)


class SecurityHeaders:
    def __init__(self, app: ASGIApp, unpolicied: frozenset[str]) -> None:
        self.app = app
        self.unpolicied = unpolicied

    async def __call__(self, scope: ASGIScope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope["path"].removeprefix(scope.get("root_path", ""))
        sandboxed = path.rstrip("/") == ARTIFACT_CONTENT_PATH

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                if sandboxed:
                    headers.update(SANDBOX_HEADERS)
                elif path not in self.unpolicied:
                    headers.setdefault("Content-Security-Policy", DASHBOARD_CSP)
            await send(message)

        await self.app(scope, receive, send_with_headers)


class DashboardApp(FastAPI):
    def build_middleware_stack(self) -> ASGIApp:
        documentation = (self.docs_url, self.redoc_url, self.swagger_ui_oauth2_redirect_url)
        return SecurityHeaders(
            super().build_middleware_stack(),
            frozenset(path for path in documentation if path is not None),
        )


def no_projects() -> schemas.ProjectsResponse:
    return schemas.ProjectsResponse([])


def create_app(
    target: Project,
    read_pull_requests: Callable[[], PullRequestListing] = no_pull_requests,
    read_projects: Callable[[], schemas.ProjectsResponse] = no_projects,
    pull_request_state: Callable[[], ListingState] = pull_requests_off,
) -> FastAPI:
    """Return a FastAPI app serving the read/write API (and built UI) for ``target``.

    The app reads no pull request unless the caller passes ``read_pull_requests``.
    """
    app = DashboardApp(title="orchestra dashboard")
    reader = Reader(target, read_pull_requests, pull_request_state)

    @app.exception_handler(store.ModelError)
    async def _model_error(_request: Request, exc: store.ModelError) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, status_code=500)

    @app.exception_handler(store.ModelNotFoundError)
    async def _model_not_found(_request: Request, exc: store.ModelNotFoundError) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, status_code=404)

    @app.exception_handler(CanonShapeError)
    @app.exception_handler(RecordShapeError)
    async def _broken_record(_request: Request, exc: Exception) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, status_code=500)

    @app.exception_handler(RegistryError)
    async def _registry_error(_request: Request, exc: RegistryError) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, status_code=500)

    @app.exception_handler(TelemetryError)
    async def _broken_run_log(_request: Request, exc: TelemetryError) -> JSONResponse:
        return JSONResponse({"error": str(exc)}, status_code=500)

    @app.exception_handler(WriteError)
    async def _write_error(_request: Request, exc: WriteError) -> JSONResponse:
        return JSONResponse({"error": exc.message}, status_code=exc.status)

    @app.exception_handler(artifacts.ArtifactReadError)
    async def _artifact_read_error(
        _request: Request, exc: artifacts.ArtifactReadError
    ) -> JSONResponse:
        status = 500
        if isinstance(exc, artifacts.ArtifactNotFound):
            status = 404
        elif isinstance(exc, artifacts.SubjectMismatch):
            status = 400
        return JSONResponse({"error": str(exc)}, status_code=status)

    @app.get("/api/projects", responses=SERVER_ERROR)
    def projects() -> schemas.ProjectsResponse:
        return read_projects()

    @app.get("/api/token", response_model=schemas.TokenResponse, responses=ERRORS)
    def token() -> schemas.TokenResponse:
        return reader.token()

    @app.get(
        "/api/events",
        response_class=StreamingResponse,
        responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
    )
    async def events(request: Request) -> StreamingResponse:
        async def stream() -> AsyncIterator[str]:
            previous: str | None = None
            refresh_at = 0.0
            while not await request.is_disconnected():
                now = monotonic()
                refresh = now >= refresh_at
                if refresh:
                    refresh_at = now + 2.0
                current = await to_thread(reader.cache.watch_token, refresh)
                if await request.is_disconnected():
                    return
                if current != previous:
                    previous = current
                    yield f"data: {current}\n\n"
                await sleep(0.2)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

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

    @app.get("/api/phase", response_model=schemas.PhaseResponse, responses=ERRORS)
    def phase(effort: str = Query(...), phase: str = Query(...)) -> schemas.PhaseResponse:
        return reader.phase(effort, phase)

    @app.get("/api/phase/review", response_model=schemas.PhaseReviewResponse, responses=ERRORS)
    def review(effort: str = Query(...), phase: str = Query(...)) -> schemas.PhaseReviewResponse:
        return reader.phase_review(effort, phase)

    @app.get(
        MEDIA_PATH,
        response_class=FileResponse,
        responses={
            **ERRORS,
            200: {"content": {"video/webm": {}, "image/webp": {}}},
            206: {"content": {"video/webm": {}, "image/webp": {}}},
            416: {"description": "Range not satisfiable"},
        },
    )
    def review_media(effort: str, phase: str, revision: str, file: str) -> FileResponse:
        path, media_type = reader.phase_media(effort, phase, revision, file)
        return FileResponse(
            path, media_type=media_type, headers={"X-Content-Type-Options": "nosniff"}
        )

    @app.post(
        "/api/phase/merge",
        response_model=schemas.PhaseMergeResponse,
        responses={
            **ERRORS,
            **SERVER_ERROR,
            403: {"model": schemas.ErrorBody},
            415: {"model": schemas.ErrorBody},
            503: {"model": schemas.ErrorBody},
        },
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/json": {"schema": schemas.PhaseMergeRequest.model_json_schema()}
                },
            },
        },
    )
    async def merge(request: Request) -> schemas.PhaseMergeResponse:
        if not await to_thread(authorize, request, target.project_root):
            raise WriteError("merge action origin or Tailscale login is forbidden", 403)
        try:
            body = schemas.PhaseMergeRequest.model_validate(await request.json())
        except (ValidationError, ValueError) as exc:
            raise WriteError("invalid merge action JSON", 400) from exc
        await to_thread(reader.require_phase, body.effort, body.phase)
        return await to_thread(start_merge, target, body)

    @app.get("/api/deliver", response_model=schemas.DeliverResponse, responses=ERRORS)
    def deliver(effort: str = Query(...), phase: str = Query(...)) -> schemas.DeliverResponse:
        return reader.deliver(effort, phase)

    @app.get("/api/deliver/transcript", response_model=schemas.TranscriptResponse, responses=ERRORS)
    def deliver_transcript(
        effort: str = Query(...), phase: str = Query(...), file: str = Query(...)
    ) -> schemas.TranscriptResponse:
        return reader.deliver_transcript(effort, phase, file)

    @app.get("/api/runs", response_model=schemas.RunsResponse, responses={**ERRORS, **SERVER_ERROR})
    def runs() -> schemas.RunsResponse:
        return reader.runs()

    @app.get(
        "/api/shipped", response_model=schemas.ShippedResponse, responses={**ERRORS, **SERVER_ERROR}
    )
    def shipped() -> schemas.ShippedResponse:
        return reader.shipped()

    @app.get("/api/runners", response_model=schemas.RunnersResponse, responses=ERRORS)
    def runners() -> schemas.RunnersResponse:
        return reader.runners()

    @app.get("/api/task", response_model=schemas.TaskResponse, responses=ERRORS)
    def task(id: str = Query(...)) -> schemas.TaskResponse:
        return reader.task(id)

    @app.get("/api/record", response_model=schemas.RecordResponse, responses=ERRORS)
    def record(id: str = Query(...)) -> schemas.RecordResponse:
        return reader.record(id)

    @app.get(
        "/api/artifact",
        response_class=Response,
        responses={**ERRORS, 200: {"content": {"application/octet-stream": {}}}},
    )
    def artifact(
        effort: str = Query(...), phase: str = Query(...), path: str = Query(...)
    ) -> Response:
        try:
            served = reader.artifact(effort, phase, path)
        except ArtifactNotFound as error:
            return JSONResponse({"error": error.message}, status_code=404, headers=SANDBOX_HEADERS)
        return Response(served.content, media_type=served.media_type, headers=SANDBOX_HEADERS)

    @app.get("/api/artifacts", responses=SERVER_ERROR)
    def artifact_library() -> schemas.ArtifactLibraryResponse:
        return reader.artifact_library()

    @app.get(
        "/api/artifacts/history",
        responses={404: ERRORS[404], **SERVER_ERROR},
    )
    def artifact_history(subject: str = Query(...)) -> schemas.ArtifactHistoryResponse:
        return reader.artifact_history(subject)

    @app.get(
        ARTIFACT_CONTENT_PATH,
        response_class=Response,
        responses={
            404: ERRORS[404],
            **SERVER_ERROR,
            200: {
                "description": "Verified artifact bytes with the media type of the stored format.",
                "content": {
                    "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
                },
            },
        },
    )
    def artifact_content(revision: str = Query(...)) -> Response:
        served = reader.artifact_content(revision)
        return Response(served.content, media_type=served.media_type)

    @app.get(
        "/api/artifacts/compare",
        responses={400: ERRORS[400], 404: ERRORS[404], **SERVER_ERROR},
    )
    def artifact_compare(
        base: str = Query(...), head: str = Query(...)
    ) -> schemas.ArtifactCompareResponse:
        return reader.artifact_compare(base, head)

    @app.get("/api/backlog", response_model=schemas.BacklogResponse, responses=ERRORS)
    def backlog(effort: str = Query(...), id: str = Query(...)) -> schemas.BacklogResponse:
        return reader.backlog(effort, id)

    @app.post("/api/backlog", response_model=schemas.OkResponse, responses=ERRORS)
    async def write_backlog(request: Request) -> schemas.OkResponse:
        body = _json_object(await request.json())
        return reader.write_backlog(body)

    if DIST.is_dir():
        if (assets := DIST / "assets").is_dir():
            app.mount(
                "/assets",
                CORSMiddleware(StaticFiles(directory=str(assets)), allow_origins=["null"]),
                name="ui-assets",
            )
        app.mount("/", StaticFiles(directory=str(DIST), html=True), name="ui")
    else:

        @app.get("/", include_in_schema=False)
        def index() -> HTMLResponse:
            return HTMLResponse(MISSING_BUILD)

    return app


def _json_object(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise WriteError("JSON body must be an object", 400)
    return TypeAdapter(dict[str, object]).validate_python(value)
