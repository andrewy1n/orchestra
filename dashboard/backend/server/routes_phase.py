"""Phase detail, review, merge, delivery, runs, task, and record routes."""

from __future__ import annotations

from asyncio import to_thread
from collections.abc import Callable

from fastapi import FastAPI, Query, Request
from fastapi.responses import FileResponse
from pydantic import ValidationError

from dashboard.backend.server import schemas
from dashboard.backend.server.errors import ERRORS, SERVER_ERROR
from dashboard.backend.server.merge_action import authorize
from dashboard.backend.server.service import Reader, WriteError
from orchestra.canon.project import Project

MEDIA_PATH = "/api/phase/review/media"


def register_phase_routes(
    app: FastAPI,
    reader: Reader,
    target: Project,
    *,
    start_merge_fn: Callable[[Project, schemas.PhaseMergeRequest], schemas.PhaseMergeResponse],
) -> None:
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
            200: {"content": {"video/webm": {}, "image/webp": {}, "image/png": {}}},
            206: {"content": {"video/webm": {}, "image/webp": {}, "image/png": {}}},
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
        return await to_thread(start_merge_fn, target, body)

    @app.get("/api/deliver", response_model=schemas.DeliverResponse, responses=ERRORS)
    def deliver(effort: str = Query(...), phase: str = Query(...)) -> schemas.DeliverResponse:
        return reader.deliver(effort, phase)

    @app.get("/api/live", response_model=schemas.LiveResponse, responses=ERRORS)
    def live() -> schemas.LiveResponse:
        return reader.live()

    @app.get("/api/deliver/story", response_model=schemas.StoryResponse, responses=ERRORS)
    def story(phase: str = Query(...)) -> schemas.StoryResponse:
        return reader.story(phase)

    @app.get(
        "/api/deliver/conversation", response_model=schemas.ConversationResponse, responses=ERRORS
    )
    def conversation(
        phase: str = Query(...), file: str = Query(...), offset: int = Query(0, ge=0)
    ) -> schemas.ConversationResponse:
        return reader.conversation(phase, file, offset)

    @app.get("/api/deliver/check", response_model=schemas.CheckOutputResponse, responses=ERRORS)
    def check(
        phase: str = Query(...), run: str = Query(...), name: str = Query(...)
    ) -> schemas.CheckOutputResponse:
        return reader.check_output(phase, run, name)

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
