from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import make_project

from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject
from orchestra.cli import main

BODY = "## Problem\n\nProblem.\n\n## Approach\n\nApproach.\n\n## Exit criteria\n\nIt ships.\n"
TICK = chr(96)


@pytest.fixture
def project(tmp_path: Path) -> Project:
    project = make_project(tmp_path)
    for effort in ("alpha", "other"):
        project.create(
            record_type="score:effort", subject=effort, payload={"goal": effort, "kind": "deliver"}
        )
    project.create(
        record_type="score:milestone",
        subject="ship",
        payload={"title": "Ship", "ordinal": 1, "effort": "alpha"},
        body="## Goal\n\nShip.\n\n## Exit criteria\n\nIt ships.",
    )
    return project


def _phase(
    project: Project,
    slug: str,
    sections: str,
    *,
    ordinal: int = 2,
    effort: str = "alpha",
    milestone: bool = False,
    states: tuple[str, ...] = (),
) -> None:
    payload: JsonObject = {"title": slug, "ordinal": ordinal, "effort": effort}
    if milestone:
        payload["milestone"] = "ship"
    record = project.create(
        record_type="score:phase", subject=slug, payload=payload, body=f"{BODY}\n{sections}"
    )
    for state in states:
        record = project.update(record["id"], transition=state)


def _check(project: Project, slug: str) -> int:
    return main(["plan", "check-outline", slug, "--cwd", str(project.project_root)])


def test_check_outline_validates_earlier_phases_and_writes_nothing(project: Project) -> None:
    _phase(
        project,
        "done",
        "## Provides\n\n- Fact one.",
        effort="other",
        states=("in_progress", "done"),
    )
    _phase(project, "planned", "## Provides\n\nFact two.", ordinal=1)
    _phase(project, "ungrouped", "")
    _phase(
        project,
        "target",
        f"## Requires\n\n- {TICK}done{TICK}: Fact one.\n- {TICK}planned{TICK}: Fact\n  two."
        "\n\n## Provides\n\nNone.",
        milestone=True,
    )
    _phase(project, "empty", "## Requires\n\nnone\n\n## Provides\n\nNONE.", milestone=True)
    before = project.records()
    assert _check(project, "target") == 0
    assert _check(project, "ungrouped") == 0
    assert _check(project, "empty") == 0
    assert project.records() == before


@pytest.mark.parametrize(
    ("sections", "problem"),
    [
        ("## Provides\n\nnone", "missing ## Requires"),
        ("## Requires\n\nnone", "missing ## Provides"),
        ("## Requires\n\n## Provides\n\nnone", "empty ## Requires"),
        ("## Requires\n\nnone\n\n## Provides", "empty ## Provides"),
        ("## Requires\n\n- earlier: Fact.\n\n## Provides\n\nnone", "malformed Requires"),
        (f"## Requires\n\n- {TICK}missing{TICK}: Fact.\n\n## Provides\n\nnone", "'missing'"),
        (f"## Requires\n\n- {TICK}withdrawn{TICK}: Fact.\n\n## Provides\n\nnone", "'withdrawn'"),
        (f"## Requires\n\n- {TICK}later{TICK}: Fact.\n\n## Provides\n\nnone", "not earlier"),
        (f"## Requires\n\n- {TICK}earlier{TICK}: Missing.\n\n## Provides\n\nnone", "'Fact.'"),
    ],
)
def test_check_outline_reports_each_problem(
    project: Project, capsys: pytest.CaptureFixture[str], sections: str, problem: str
) -> None:
    _phase(project, "earlier", "## Provides\n\nFact.", ordinal=1)
    _phase(project, "later", "## Provides\n\nFact.", ordinal=3)
    _phase(project, "withdrawn", "", states=("withdrawn",))
    _phase(project, "target", sections, milestone=True)
    assert _check(project, "target") == 1
    assert problem in capsys.readouterr().err


def test_check_outline_reports_unknown_target(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    project = make_project(tmp_path)
    assert _check(project, "unknown-phase") != 0
    assert "unknown-phase" in capsys.readouterr().err
