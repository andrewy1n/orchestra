from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from record_readers.plant import plant

from orchestra.canon.validation import ValidationError
from orchestra.conductor.tasks.task_landing import land_and_close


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


def test_incidental_land_refuses_the_matching_acceptance_without_running_it(tmp_path: Path) -> None:
    project = make_project(tmp_path)
    seed_effort(project)
    (tmp_path / "base.txt").write_text("base\n")
    subprocess.run(["git", "-C", str(tmp_path), "add", "base.txt"], check=True)
    subprocess.run(["git", "-C", str(tmp_path), "commit", "-qm", "base"], check=True)
    item = create(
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
    project.update(item["id"], record_type="score:work-item", transition="in_progress")
    acceptance = plant(
        project,
        "score:acceptance",
        "incidental-one",
        {"method": "check", "phase": "", "effort": "alpha", "verify_command": "true"},
    )
    evidence = tmp_path / "evidence.json"
    evidence.write_text(
        json.dumps(
            {
                "subject": "incidental-one",
                "kind": "incidental",
                "result": "pass",
                "verdict": "pass",
                "evidence": "ran the acceptance",
            }
        )
    )

    landing = land_and_close(project, tmp_path, "incidental-one", evidence)

    assert landing.landed.phase is None
    assert [
        (check.acceptance_id, check.exit_code, check.message) for check in landing.landed.checks
    ] == [(acceptance["id"], 4, "Acceptance has no phase.")]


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
