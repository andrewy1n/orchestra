from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from subprocess import CompletedProcess

import pytest

pytest.importorskip("fastapi")
from conftest import REPO_ROOT
from fastapi.testclient import TestClient

sys.path.insert(0, str(REPO_ROOT))
from dashboard.backend.server.app import create_app
from orchestra.canon.project import open_store

Cli = Callable[..., CompletedProcess[str]]


def _create_area(cli: Cli, subject: str, **payload: str) -> CompletedProcess[str]:
    return cli(
        "create",
        "--type",
        "composer:area",
        "--subject",
        subject,
        "--payload",
        json.dumps({"title": subject, **payload}),
        "--body",
        "## Scope\n\nInvoices.\n",
    )


def test_areas_name_their_icon_and_leave_it_blank_when_unset(store: Path, cli: Cli) -> None:
    for result in (_create_area(cli, "billing", icon="credit-card"), _create_area(cli, "search")):
        assert result.returncode == 0, result.stdout + result.stderr
    response = TestClient(create_app(open_store(store))).get("/api/areas")
    assert response.status_code == 200, response.text
    assert {area["subject"]: area["icon"] for area in response.json()} == {
        "billing": "credit-card",
        "search": "",
    }


@pytest.mark.usefixtures("store")
def test_an_area_refuses_an_icon_outside_the_list(cli: Cli) -> None:
    result = _create_area(cli, "billing", icon="unicorn")
    assert result.returncode != 0
    assert "icon" in result.stdout + result.stderr
