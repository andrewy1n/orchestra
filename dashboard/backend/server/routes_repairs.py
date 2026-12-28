"""Repairs and repair sign-off routes."""

from asyncio import to_thread

from fastapi import FastAPI, Request
from pydantic import ValidationError

from dashboard.backend.server import schemas
from dashboard.backend.server.errors import ERRORS, SERVER_ERROR
from dashboard.backend.server.merge_action import authorize
from dashboard.backend.server.service import Reader, WriteError
from orchestra.tools import Git


def register_repair_routes(app: FastAPI, reader: Reader) -> None:
    @app.get("/api/repairs", responses={**ERRORS, **SERVER_ERROR})
    def repairs() -> schemas.RepairsResponse:
        return reader.repairs()

    @app.get("/api/repairs/{slug}", responses={**ERRORS, **SERVER_ERROR})
    def repair(slug: str) -> schemas.RepairDetail:
        return reader.repair(slug)

    @app.post(
        "/api/repairs/{slug}/sign-off",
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
                    "application/json": {"schema": schemas.RepairSignOffRequest.model_json_schema()}
                },
            },
        },
    )
    async def sign_off(slug: str, request: Request) -> schemas.OkResponse:
        root = reader.target.project_root
        if not await to_thread(authorize, request, root):
            raise WriteError("sign-off origin or Tailscale login is forbidden", 403)
        try:
            body = schemas.RepairSignOffRequest.model_validate(await request.json())
        except (ValidationError, ValueError) as exc:
            raise WriteError("invalid sign-off JSON", 400) from exc
        signer = request.headers.get("tailscale-user-login")
        if signer is None:
            signer = await to_thread(Git(root).text, "config", "user.name")
        return await to_thread(reader.sign_off_repair, slug, body.head, signer)
