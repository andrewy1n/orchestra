from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort

from orchestra.canon.validation import ValidationError


def test_incidental_work_item_may_have_empty_phase(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    seed_effort(project)
    create(
        project,
        "score:work-item",
        "incidental-one",
        {
            "title": "Tweak",
            "phase": "",
            "kind": "incidental",
            "assignee": "",
            "effort": "alpha",
        },
    )
    errors = project.validate()
    assert errors == []


def test_incidental_acceptance_cannot_be_created(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    seed_effort(project)
    with pytest.raises(ValidationError, match="score:acceptance"):
        create(
            project,
            "score:acceptance",
            "incidental-one",
            {"method": "check", "phase": "", "effort": "alpha", "verify_command": "true"},
        )
