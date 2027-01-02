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


def _shape(
    *,
    risks: tuple[str, ...] = ("one risk",),
    size: int | None = 1500,
    files: tuple[str, ...] = ("src/**",),
) -> str:
    lines = ["## Shape", ""]
    lines.extend(f"- Risk: {risk}" for risk in risks)
    if size is not None:
        lines.append(f"- Size: {size}")
    lines.append("- Files: " + " ".join(f"{TICK}{path}{TICK}" for path in files))
    return "\n".join(lines)


def _milestone_phase(
    project: Project,
    slug: str,
    *,
    ordinal: int = 1,
    states: tuple[str, ...] = (),
    shape: str | None = None,
    requires: str = "",
    provides: str = "none",
) -> None:
    sections = f"## Requires\n\n{requires or 'none'}\n\n## Provides\n\n{provides}"
    if shape is not None:
        sections = f"{shape}\n\n{sections}"
    _phase(project, slug, sections, ordinal=ordinal, milestone=True, states=states)


def test_check_outline_accepts_a_correct_shape(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    _phase(project, "target", _shape())

    assert _check(project, "target") == 0
    assert capsys.readouterr().err == ""


def test_check_outline_reports_a_shape_problem_and_exits_one(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    bad = "- Size: zero"
    _phase(project, "target", _shape().replace("- Size: 1500", bad))

    assert _check(project, "target") == 1
    err = capsys.readouterr().err
    assert bad in err
    assert "positive whole number" in err


def test_several_risks_is_a_warning_and_not_a_problem(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    _phase(project, "target", _shape(risks=("one", "two")))

    assert _check(project, "target") == 0
    err = capsys.readouterr().err
    assert "warning: several-risks:" in err
    assert "warning: several-risks:" in err.splitlines()[0]
    assert "problem" not in err.lower()


def test_one_risk_has_no_several_risks_warning(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    _phase(project, "target", _shape(risks=("one",)))

    assert _check(project, "target") == 0
    assert "several-risks" not in capsys.readouterr().err


def test_standalone_phase_warns_above_3000_lines_but_not_below_1000(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    _phase(project, "large", _shape(size=3001))
    assert _check(project, "large") == 0
    assert "warning: size-outside-target:" in capsys.readouterr().err

    _phase(project, "small", _shape(size=500), ordinal=3)
    assert _check(project, "small") == 0
    assert capsys.readouterr().err == ""


def test_milestone_phase_warns_below_1000_lines(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    _milestone_phase(project, "small", shape=_shape(size=500))

    assert _check(project, "small") == 0
    err = capsys.readouterr().err
    assert "warning: size-outside-target:" in err
    assert "below 1000" in err or "below 1,000" in err or "below 1000" in err.replace(",", "")


def test_size_within_target_has_no_size_warning(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    _milestone_phase(project, "target", shape=_shape(size=1000))
    assert _check(project, "target") == 0
    assert "size-outside-target" not in capsys.readouterr().err


def test_shape_missing_warns_for_a_planned_milestone_phase_only(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    _milestone_phase(project, "planned")
    assert _check(project, "planned") == 0
    assert "warning: shape-missing:" in capsys.readouterr().err

    _milestone_phase(project, "running", ordinal=2, states=("in_progress",))
    assert _check(project, "running") == 0
    assert "shape-missing" not in capsys.readouterr().err

    _milestone_phase(project, "done", ordinal=3, states=("in_progress", "done"))
    assert _check(project, "done") == 0
    assert "shape-missing" not in capsys.readouterr().err

    _phase(project, "standalone", "", ordinal=4)
    assert _check(project, "standalone") == 0
    assert "shape-missing" not in capsys.readouterr().err


def test_neighbouring_small_phases_get_a_small_phases_warning_with_the_other_slug(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    _milestone_phase(project, "first", ordinal=1, shape=_shape(size=500, files=("src/**",)))
    _milestone_phase(project, "second", ordinal=2, shape=_shape(size=600, files=("src/a.py",)))

    assert _check(project, "first") == 0
    assert "warning: small-phases second:" in capsys.readouterr().err
    assert _check(project, "second") == 0
    assert "warning: small-phases first:" in capsys.readouterr().err


def test_small_phases_need_shared_files_and_two_small_sizes(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    _milestone_phase(project, "first", ordinal=1, shape=_shape(size=500, files=("src/**",)))
    _milestone_phase(project, "second", ordinal=2, shape=_shape(size=1500, files=("src/a.py",)))
    _milestone_phase(project, "third", ordinal=3, shape=_shape(size=1501, files=("src/a.py",)))

    assert _check(project, "second") == 0
    assert "small-phases" not in capsys.readouterr().err


def test_independent_open_phases_that_share_files_get_a_files_shared_warning(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    _milestone_phase(project, "first", ordinal=1, shape=_shape(size=1500, files=("src/a.py",)))
    _milestone_phase(project, "middle", ordinal=2, shape=_shape(size=1500, files=("docs/**",)))
    _milestone_phase(project, "last", ordinal=3, shape=_shape(size=1500, files=("src/**",)))

    assert _check(project, "first") == 0
    assert "warning: files-shared last:" in capsys.readouterr().err
    assert _check(project, "last") == 0
    assert "warning: files-shared first:" in capsys.readouterr().err


def test_a_requires_chain_suppresses_the_files_shared_warning(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    _milestone_phase(
        project,
        "first",
        ordinal=1,
        shape=_shape(size=1500, files=("src/**",)),
        provides="Fact.",
    )
    _milestone_phase(
        project,
        "second",
        ordinal=2,
        shape=_shape(size=1500, files=("src/a.py",)),
        requires=f"- {TICK}first{TICK}: Fact.",
    )

    assert _check(project, "second") == 0
    assert "files-shared" not in capsys.readouterr().err
    assert _check(project, "first") == 0
    assert "files-shared" not in capsys.readouterr().err


def test_pair_warnings_do_not_compare_done_or_withdrawn_phases(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    _milestone_phase(project, "first", ordinal=1, shape=_shape(size=500, files=("src/**",)))
    _milestone_phase(
        project,
        "second",
        ordinal=2,
        states=("withdrawn",),
        shape=_shape(size=500, files=("src/**",)),
    )
    _milestone_phase(
        project,
        "third",
        ordinal=3,
        states=("in_progress", "done"),
        shape=_shape(size=500, files=("src/**",)),
    )

    assert _check(project, "first") == 0
    assert "small-phases" not in capsys.readouterr().err
    assert "files-shared" not in capsys.readouterr().err
