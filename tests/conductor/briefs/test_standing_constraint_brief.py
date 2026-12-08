from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import make_project

from orchestra.canon.project import Project
from orchestra.canon.validation import ValidationError

EFFORT = "refunds-effort"
PHASE = "refunds"
RULE = "Only billing adapters may import the Stripe SDK."
BASIS = "Provider access belongs in billing adapters."
PHASE_BODY = (
    "## Problem\nSupport refunds.\n"
    "## Approach\nUse the payments API.\n"
    "## Exit criteria\nVerify the result.\n"
    "## Landing\nUse a phase worktree.\n"
)


def _seed(root: Path) -> tuple[Project, str]:
    project = make_project(root)
    project.create(
        record_type="score:effort",
        subject=EFFORT,
        payload={"goal": "Refunds", "kind": "deliver"},
    )
    project.create(
        record_type="score:phase",
        subject=PHASE,
        payload={"title": PHASE, "ordinal": 1, "effort": EFFORT, "weight": "light"},
        body=PHASE_BODY,
    )
    constraint = project.create(
        record_type="score:standing-constraint",
        subject="stripe-sdk-isolation",
        payload={
            "area": "payments",
            "rule": RULE,
            "check": "uv run pytest tests/architecture/test_stripe_imports.py",
        },
        body=f"## Basis\n\n{BASIS}\n",
    )
    return project, constraint["id"]


def test_design_record_cannot_pin_standing_constraints(tmp_path: Path) -> None:
    project, constraint_id = _seed(tmp_path)

    with pytest.raises(ValidationError, match="retired"):
        project.create(
            record_type="score:design",
            subject="refunds-design",
            payload={
                "phase": PHASE,
                "effort": EFFORT,
                "decisions": [],
                "standing_constraints": [constraint_id],
            },
            body="## Architecture\nRetired.\n",
        )

    assert project.list("score:design") == []
    assert (
        project.resolve("score:standing-constraint", "stripe-sdk-isolation")["id"] == constraint_id
    )
