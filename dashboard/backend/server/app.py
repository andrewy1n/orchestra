"""FastAPI application factory for the web dashboard launcher.

Serves the Vite production build from ``dashboard/frontend/dist`` at ``/``
when it exists.
"""

from asyncio import sleep
from collections.abc import Callable
from pathlib import Path
from time import monotonic

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import MutableHeaders
from starlette.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Message, Receive, Send
from starlette.types import Scope as ASGIScope

from dashboard.backend.artifact import SANDBOX_HEADERS
from dashboard.backend.server import schemas
from dashboard.backend.server.errors import (
    ERRORS as ERRORS,
)
from dashboard.backend.server.errors import (
    SERVER_ERROR as SERVER_ERROR,
)
from dashboard.backend.server.errors import register_error_handlers
from dashboard.backend.server.merge_action import start_merge
from dashboard.backend.server.routes_artifacts import (
    ARTIFACT_CONTENT_PATH as ARTIFACT_CONTENT_PATH,
)
from dashboard.backend.server.routes_artifacts import register_artifacts_routes
from dashboard.backend.server.routes_environments import register_environment_routes
from dashboard.backend.server.routes_events import register_events_routes
from dashboard.backend.server.routes_phase import (
    MEDIA_PATH as MEDIA_PATH,
)
from dashboard.backend.server.routes_phase import register_phase_routes
from dashboard.backend.server.routes_repairs import register_repair_routes
from dashboard.backend.server.routes_work import register_work_routes
from dashboard.backend.server.service import (
    Reader,
    no_pull_requests,
    pull_requests_off,
)
from dashboard.backend.shipped import ListingState
from orchestra.canon.project import Project
from orchestra.views.read.pull_requests import PullRequestListing

DIST = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
MISSING_BUILD = (
    "No web build at dashboard/frontend/dist. Run `npm run build` in dashboard/frontend."
)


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
    *,
    environment_controls: bool = True,
) -> FastAPI:
    """Return a FastAPI app serving the read/write API (and built UI) for ``target``.

    The app reads no pull request unless the caller passes ``read_pull_requests``.
    """
    app = DashboardApp(title="orchestra dashboard")
    reader = Reader(target, read_pull_requests, pull_request_state)

    register_error_handlers(app)
    register_events_routes(
        app,
        reader,
        read_projects,
        sleep_fn=lambda seconds: sleep(seconds),
        monotonic_fn=lambda: monotonic(),
    )
    register_work_routes(app, reader)
    register_repair_routes(app, reader)
    register_phase_routes(
        app,
        reader,
        target,
        start_merge_fn=lambda project, body: start_merge(project, body),
    )
    register_artifacts_routes(app, reader)
    register_environment_routes(app, target, controls=environment_controls)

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
