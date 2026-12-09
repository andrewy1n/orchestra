from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from canon_support import create, make_project, seed_effort

from orchestra.canon.validation import ValidationError

LIGHT_BODY = (
    "## Problem\n\nShip two outcomes.\n\n"
    "## Approach\n\nHold both in the phase body.\n\n"
    "## Exit criteria\n\nR1 and R2 both hold.\n\n"
    "## Requirements\n\nR1: First outcome.\nR2: Second outcome.\n"
)


def test_light_phase_body_holds_multiple_requirements(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    seed_effort(project)
    record = create(
        project,
        "score:phase",
        "light-one",
        {"title": "Light", "ordinal": 2, "effort": "alpha", "weight": "light"},
        LIGHT_BODY,
    )
    assert project.validate() == []
    body = record.get("body")
    assert isinstance(body, str)
    assert "R1: First outcome." in body
    assert "R2: Second outcome." in body


def test_phase_weight_rejects_an_unknown_value(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    seed_effort(project)
    with pytest.raises(ValidationError):
        create(
            project,
            "score:phase",
            "odd",
            {"title": "Odd", "ordinal": 2, "effort": "alpha", "weight": "medium"},
        )
