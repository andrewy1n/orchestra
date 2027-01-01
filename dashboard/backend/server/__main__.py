#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["fastapi", "uvicorn", "pillow>=11", "simplejpeg>=1.7"]
# ///
"""Loopback FastAPI server for the artifact stores of the launch and registered projects.

Bind address is always 127.0.0.1 (``--host`` is accepted and ignored).
"""

from __future__ import annotations

import argparse
import sys
from functools import partial
from pathlib import Path

from fastapi import FastAPI

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from dashboard.backend.server.app import create_app
from dashboard.backend.server.closer import MergedPhaseCloser
from dashboard.backend.server.projects import ProjectApps, list_projects
from dashboard.backend.server.pull_requests import PullRequestCache
from orchestra.canon.project import Project, StoreBindingError
from orchestra.canon.registry import STORE_FAILURES, RegistryError, registered_projects
from orchestra.canon.workspace import Access, StoreNotReady, Workspace

HOST = "127.0.0.1"


def launch_project() -> Project:
    """Open the store of the current directory, else the first registered project that opens."""
    try:
        return Workspace.resolve(Path.cwd(), access=Access.WRITE).open()
    except StoreNotReady as exc:
        if exc.cause is not None:
            raise
        for entry in registered_projects():
            try:
                return entry.open()
            except STORE_FAILURES as error:
                print(f"dashboard: skipped project {entry.id}: {error}", file=sys.stderr)
        raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Orchestra web dashboard")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument(
        "--host",
        default=HOST,
        help="Ignored; the server always binds 127.0.0.1.",
    )
    args = parser.parse_args(argv)

    try:
        target = launch_project()
    except StoreNotReady as exc:
        searched = ", ".join(str(path) for path in exc.searched)
        print(f"store_not_ready: no store found; searched: {searched}", file=sys.stderr)
        return 1
    except (RegistryError, StoreBindingError) as exc:
        print(exc, file=sys.stderr)
        return 1

    import uvicorn

    def build(project: Project) -> FastAPI:
        pull_requests = PullRequestCache(project.project_root)
        return create_app(
            project,
            pull_requests.current,
            partial(list_projects, target),
            pull_requests.state,
        )

    app = ProjectApps(target, build(target), build)
    MergedPhaseCloser(target).start()
    uvicorn.run(app, host=HOST, port=args.port, proxy_headers=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
