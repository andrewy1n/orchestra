"""Project, change-token, and SSE event stream routes."""

from __future__ import annotations

from asyncio import to_thread
from collections.abc import AsyncIterator, Awaitable, Callable

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from dashboard.backend.server import schemas
from dashboard.backend.server.errors import ERRORS, SERVER_ERROR
from dashboard.backend.server.service import Reader


def build_events_router(
    reader: Reader,
    read_projects: Callable[[], schemas.ProjectsResponse],
    *,
    sleep_fn: Callable[[float], Awaitable[None]],
    monotonic_fn: Callable[[], float],
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/projects", responses=SERVER_ERROR)
    def projects() -> schemas.ProjectsResponse:
        return read_projects()

    @router.get("/api/token", response_model=schemas.TokenResponse, responses=ERRORS)
    def token() -> schemas.TokenResponse:
        return reader.token()

    @router.get(
        "/api/events",
        response_class=StreamingResponse,
        responses={200: {"content": {"text/event-stream": {"schema": {"type": "string"}}}}},
    )
    async def events(request: Request) -> StreamingResponse:
        async def stream() -> AsyncIterator[str]:
            previous: str | None = None
            refresh_at = 0.0
            while not await request.is_disconnected():
                now = monotonic_fn()
                refresh = now >= refresh_at
                if refresh:
                    refresh_at = now + 2.0
                current = await to_thread(reader.cache.watch_token, refresh)
                if await request.is_disconnected():
                    return
                if current != previous:
                    previous = current
                    yield f"data: {current}\n\n"
                await sleep_fn(0.2)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return router
