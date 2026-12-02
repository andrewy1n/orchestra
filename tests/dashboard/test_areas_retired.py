"""Oracles for retired areas in the areas endpoint."""

from __future__ import annotations

from test_areas import _area, _areas, _create


def test_r10_areas_endpoint_omits_retired_areas(store, cli):
    _area(cli, "billing-live", "Billing Live", "Live billing.")
    _create(
        cli,
        "composer:area",
        "billing-old",
        {"title": "Billing Old", "status": "retired", "replaced_by": "billing-live"},
        "## Scope\n\nOld billing.\n",
    )
    assert [area["subject"] for area in _areas(store)] == ["billing-live"]
