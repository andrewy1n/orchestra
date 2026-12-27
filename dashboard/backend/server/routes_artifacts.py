"""Phase artifact and artifact library routes."""

from __future__ import annotations

from fastapi import APIRouter, Query
from fastapi.responses import JSONResponse, Response

from dashboard.backend.artifact import SANDBOX_HEADERS, ArtifactNotFound
from dashboard.backend.server import schemas
from dashboard.backend.server.errors import ERRORS, SERVER_ERROR
from dashboard.backend.server.service import Reader

ARTIFACT_CONTENT_PATH = "/api/artifacts/content"


def build_artifacts_router(reader: Reader) -> APIRouter:
    router = APIRouter()

    @router.get(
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

    @router.get("/api/artifacts", responses=SERVER_ERROR)
    def artifact_library() -> schemas.ArtifactLibraryResponse:
        return reader.artifact_library()

    @router.get(
        "/api/artifacts/history",
        responses={404: ERRORS[404], **SERVER_ERROR},
    )
    def artifact_history(subject: str = Query(...)) -> schemas.ArtifactHistoryResponse:
        return reader.artifact_history(subject)

    @router.get(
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

    @router.get(
        "/api/artifacts/compare",
        responses={400: ERRORS[400], 404: ERRORS[404], **SERVER_ERROR},
    )
    def artifact_compare(
        base: str = Query(...), head: str = Query(...)
    ) -> schemas.ArtifactCompareResponse:
        return reader.artifact_compare(base, head)

    return router
