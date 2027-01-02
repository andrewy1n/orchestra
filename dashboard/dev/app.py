from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI

from dashboard.backend.server.app import create_app
from dashboard.backend.server.pull_requests import PullRequestCache
from dashboard.dev.fakes import fake_phase_review, fake_start_merge
from dashboard.dev.live import hold_milestone_runs
from dashboard.dev.store import fake_bin, open_preview_store, project_root
from orchestra.canon.project import Project

_fakes_installed = False


def install_fakes() -> None:
    global _fakes_installed
    if _fakes_installed:
        return
    patch("dashboard.backend.review.phase_review", fake_phase_review).start()
    patch("dashboard.backend.server.app.start_merge", fake_start_merge).start()
    _fakes_installed = True


def fixture_environment_controls() -> bool:
    return os.environ.get("ORCHESTRA_E2E_ENVIRONMENT_CONTROLS") == "1"


def create_fixture_app(project: Project, *, environment_controls: bool = False) -> FastAPI:
    pull_requests = PullRequestCache(project.project_root)
    return create_app(
        project,
        pull_requests.current,
        pull_request_state=pull_requests.state,
        environment_controls=environment_controls,
    )


def create_preview_app() -> FastAPI:
    data = Path(_required("ORCHESTRA_DEV_DATA"))
    project = open_preview_store(data)
    bin_dir = fake_bin(data)
    if bin_dir.is_dir():
        os.environ["PATH"] = os.pathsep.join([str(bin_dir), os.environ.get("PATH", "")])
    hold_milestone_runs(project_root(data))
    install_fakes()
    return create_fixture_app(project)


def _required(name: str) -> str:
    from dashboard.dev.errors import DashboardDevError

    value = os.environ.get(name)
    if not value:
        raise DashboardDevError(f"{name} is required")
    return value
