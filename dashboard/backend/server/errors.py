"""HTTP error response schemas and FastAPI exception handlers for the dashboard."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from dashboard.backend.server import schemas
from dashboard.backend.server.service import WriteError
from orchestra.canon.errors import RecordShapeError as CanonShapeError
from orchestra.canon.registry import RegistryError
from orchestra.conductor.agents.telemetry import TelemetryError
from orchestra.conductor.landing.gate import DescentReadError
from orchestra.tuner.evidence.record_facts import RecordShapeError
from orchestra.views.read import artifacts, store

ERRORS: dict[int | str, dict[str, object]] = {
    400: {"model": schemas.ErrorBody},
    404: {"model": schemas.ErrorBody},
    409: {"model": schemas.ErrorBody},
}
SERVER_ERROR: dict[int | str, dict[str, object]] = {500: {"model": schemas.ErrorBody}}


def register_error_handlers(app: FastAPI) -> None:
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

    @app.exception_handler(DescentReadError)
    async def _descent_read_error(_request: Request, exc: DescentReadError) -> JSONResponse:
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
