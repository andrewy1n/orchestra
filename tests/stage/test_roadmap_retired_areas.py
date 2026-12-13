"""Oracle tests for retired areas in the roadmap view."""

from __future__ import annotations

import json

from tests.stage.test_roadmap_view import roadmap


def _area(cli, subject: str, payload: dict) -> None:
    result = cli(
        "create",
        "--type",
        "composer:area",
        "--subject",
        subject,
        "--payload",
        json.dumps(payload),
        "--body",
        "## Scope\n\nScope for testing.",
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_r10_roadmap_omits_retired_areas(store, cli):
    _area(cli, "billing-live", {"title": "Billing Live"})
    _area(
        cli,
        "billing-old",
        {"title": "Billing Old", "status": "retired", "replaced_by": "billing-live"},
    )
    text = roadmap(store)
    assert "## billing-live\n" in text
    assert "billing-old" not in text
