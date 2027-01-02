"""Serve the launch project at `/` and each registered project under `/p/<id>/`."""

from __future__ import annotations

import re
import threading
from asyncio import to_thread
from collections.abc import Callable
from pathlib import Path

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from dashboard.backend.server import schemas
from orchestra.canon.errors import UnmigratedStoreError
from orchestra.canon.project import Project
from orchestra.canon.registry import (
    STORE_FAILURES,
    RegistryError,
    find_project,
    registered_projects,
    same_records,
)

PROJECT_PATH = re.compile(r"(/p/([^/]+))(/.*)?")


def list_projects(launch: Project) -> schemas.ProjectsResponse:
    """Return the registered projects, plus the launch project when it is not registered."""
    rows: list[schemas.ProjectRow] = []
    for entry in registered_projects():
        fault, is_launch = "", False
        try:
            target = entry.open(read_only=True)
            target.probe_records()
            is_launch = same_records(target, launch)
        # nosemgrep: orchestra.fail-loud-except -- an unmigrated store is not a project fault
        except UnmigratedStoreError:
            pass
        except STORE_FAILURES as error:
            fault = str(error)
        rows.append(
            schemas.ProjectRow(
                id=entry.id, name=entry.name, root=str(entry.root), launch=is_launch, error=fault
            )
        )
    if not any(row.launch for row in rows):
        root = launch.project_root
        rows.insert(
            0, schemas.ProjectRow(id=None, name=root.name, root=str(root), launch=True, error="")
        )
    return schemas.ProjectsResponse(rows)


class ProjectApps:
    """Route each request to the app of the project that its path names.

    An app opens on the first API request for its project and stays open.
    """

    def __init__(
        self, launch: Project, launch_app: ASGIApp, build: Callable[[Project], ASGIApp]
    ) -> None:
        self._launch = launch
        self._launch_app = launch_app
        self._build = build
        self._apps: dict[tuple[str, Path], ASGIApp] = {}
        self._opening: dict[tuple[str, Path], threading.Lock] = {}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        match = PROJECT_PATH.fullmatch(scope["path"]) if scope["type"] == "http" else None
        if match is None:
            await self._launch_app(scope, receive, send)
            return
        prefix, project_id, rest = match.groups()
        scoped = {**scope, "root_path": prefix, "path": prefix + (rest or "/")}
        if not (rest or "").startswith("/api/"):
            await self._launch_app(scoped, receive, send)
            return
        try:
            app = await to_thread(self._app, project_id)
        except RegistryError as error:
            await _error(str(error), 500)(scope, receive, send)
            return
        except STORE_FAILURES as error:
            await _error(f"Cannot open project {project_id}: {error}", 503)(scope, receive, send)
            return
        if app is None:
            await _error(f"No project is registered as {project_id}", 404)(scope, receive, send)
            return
        await app(scoped, receive, send)

    def _app(self, project_id: str) -> ASGIApp | None:
        entry = find_project(project_id)
        if entry is None:
            return None
        key = (entry.id, entry.root)
        if key in self._apps:
            return self._apps[key]
        with self._opening.setdefault(key, threading.Lock()):
            if key not in self._apps:
                target = entry.open()
                shared = target.store_path == self._launch.store_path
                self._apps[key] = self._launch_app if shared else self._build(target)
            return self._apps[key]


def _error(message: str, status: int) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)
