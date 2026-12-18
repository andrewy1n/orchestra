from __future__ import annotations

import json
from pathlib import Path

import pytest
from canon_support import create
from conductor_support import CLOSE_PHASE as PHASE
from conductor_support import Landed, fake_gh_on_path, make_landed

from orchestra.canon.project import Project
from orchestra.cli import main
from orchestra.score.planning.milestone import Criterion, MilestoneReport, phase_outcome

MILESTONE = "ship"
SHIPS = "The thing ships."
GOAL = "Carry the milestone purpose."
STORED = "Schema still stores this heading."
DOCUMENTED = "The thing is documented."
MILESTONE_BODY = f"""## Goal

Ship the thing.

## Exit criteria

- {SHIPS}
- The thing is
  documented.
"""


def _body(met: str = "") -> str:
    section = f"\n### Met exit criteria\n\n- {met}\n" if met else ""
    return (
        "## Problem\n\np\n\n## Approach\n\na\n\n## Exit criteria\n\ne\n\n"
        f"## Outcome\n\n### Landed\n\n- work\n{section}"
    )


def _join_milestone(project: Project, met: str = "", criteria: str = "") -> None:
    create(
        project,
        "score:milestone",
        MILESTONE,
        {"title": "Ship", "ordinal": 1, "effort": "alpha"},
        f"## Goal\n\no\n\n## Exit criteria\n\n{criteria}\n" if criteria else MILESTONE_BODY,
    )
    phase = project.resolve("score:phase", PHASE)
    project.update(
        phase["id"],
        payload={"title": "Phase one", "ordinal": 2, "effort": "alpha", "milestone": MILESTONE},
        body=_body(met) + "\n## Landing\n",
    )


def _sibling(project: Project, subject: str, ordinal: int, *states: str, met: str = "") -> None:
    record = create(
        project,
        "score:phase",
        subject,
        {"title": subject, "ordinal": ordinal, "effort": "alpha", "milestone": MILESTONE},
        _body(met),
    )
    for state in states:
        record = project.update(record["id"], transition=state)


@pytest.fixture
def landed(tmp_path: Path) -> Landed:
    return make_landed(tmp_path)


def test_close_refuses_an_open_phase_without_an_outcome(tmp_path: Path) -> None:
    landed = make_landed(tmp_path, outcome=False)

    result = landed.close(landed.states())

    assert not result.ready
    [refusal] = result.refusals
    assert "has no ## Outcome" in refusal
    assert "canon supersede --type score:phase --id" in refusal
    assert landed.phase_tree.is_dir()
    assert landed.task_tree.is_dir()
    assert landed.project.resolve("score:phase", PHASE)["lifecycle_state"] == "planned"


def test_close_cleans_up_a_done_phase_without_an_outcome(tmp_path: Path) -> None:
    landed = make_landed(tmp_path, outcome=False)
    record = landed.project.resolve("score:phase", PHASE)
    for state in ("in_progress", "done"):
        record = landed.project.update(record["id"], transition=state)

    result = landed.close(landed.states())

    assert result.ready
    assert not landed.phase_tree.exists()


def test_a_phase_outside_a_milestone_has_no_report(landed: Landed) -> None:
    assert landed.close(landed.states()).milestone is None


def test_close_lists_later_phases_and_holds_the_criteria(landed: Landed) -> None:
    _join_milestone(landed.project)
    _sibling(landed.project, "earlier", 1)
    _sibling(landed.project, "next", 3)
    _sibling(landed.project, "dropped", 4, "withdrawn")

    report = landed.close(landed.states()).milestone

    assert report == MilestoneReport(MILESTONE, ("next",), (), "Ship the thing.")


def test_the_last_phase_reports_each_criterion(landed: Landed) -> None:
    _join_milestone(landed.project, met=SHIPS)
    _sibling(landed.project, "earlier", 1, "in_progress", "done")
    _sibling(landed.project, "dropped", 3, "withdrawn")

    result = landed.close(landed.states())

    assert result.ready
    assert result.milestone == MilestoneReport(
        MILESTONE, (), (Criterion(SHIPS, True), Criterion(DOCUMENTED, False)), "Ship the thing."
    )


def test_an_earlier_outcome_can_meet_a_criterion(landed: Landed) -> None:
    _join_milestone(landed.project, met=SHIPS)
    _sibling(landed.project, "earlier", 1, "in_progress", "done", met=DOCUMENTED)

    report = landed.close(landed.states()).milestone

    assert report is not None
    assert report.unmet == ()


def test_close_prints_the_milestone_report(
    landed: Landed, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _join_milestone(landed.project, met=SHIPS)
    fake_gh_on_path(landed.repo.parent / "bin", monkeypatch, landed, "MERGED")

    code = main(
        [
            "close",
            "--phase",
            PHASE,
            "--cwd",
            str(landed.repo),
            "--store",
            str(landed.project.project_root),
        ]
    )

    assert code == 0
    assert json.loads(capsys.readouterr().out)["milestone"] == {
        "subject": MILESTONE,
        "goal": "Ship the thing.",
        "later_phases": [],
        "exit_criteria": [
            {"criterion": SHIPS, "met": True},
            {"criterion": DOCUMENTED, "met": False},
        ],
    }


@pytest.mark.parametrize(
    "criteria",
    [
        f"1. {SHIPS}\n2. The thing is\ndocumented.",
        f"{SHIPS}\n\nThe thing is\ndocumented.",
        f"* [ ] {SHIPS}\n* [x] {DOCUMENTED}",
    ],
    ids=["numbered", "prose", "checkboxes"],
)
def test_each_criterion_is_reported_in_any_list_shape(landed: Landed, criteria: str) -> None:
    _join_milestone(landed.project, criteria=criteria)

    report = landed.close(landed.states()).milestone

    assert report is not None
    assert report.unmet == (SHIPS, DOCUMENTED)


def _join_goal(project: Project) -> str:
    create(
        project,
        "score:milestone",
        MILESTONE,
        {"title": "Ship", "ordinal": 1, "effort": "alpha"},
        f"## Goal\n\n{GOAL}\n\n## Outcome\n\n{STORED}\n\n## Exit criteria\n\n- {SHIPS}\n",
    )
    phase = project.resolve("score:phase", PHASE)
    updated = project.update(
        phase["id"],
        payload={"title": "Phase one", "ordinal": 2, "effort": "alpha", "milestone": MILESTONE},
        body=_body() + "\n## Landing\n",
    )
    return updated.get("body") or ""


def test_close_reports_milestone_goal_apart_from_phase_outcome(landed: Landed) -> None:
    body = _join_goal(landed.project)
    outcome = phase_outcome(body)

    report = landed.close(landed.states()).milestone

    assert outcome is not None
    assert outcome.landed == "- work"
    assert report is not None
    assert report.goal == GOAL
    assert report.goal != STORED


def test_close_prints_milestone_goal(
    landed: Landed, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _join_goal(landed.project)
    fake_gh_on_path(landed.repo.parent / "bin", monkeypatch, landed, "MERGED")

    code = main(
        [
            "close",
            "--phase",
            PHASE,
            "--cwd",
            str(landed.repo),
            "--store",
            str(landed.project.project_root),
        ]
    )

    assert code == 0
    milestone = json.loads(capsys.readouterr().out)["milestone"]
    assert milestone["goal"] == GOAL
    assert milestone["goal"] != STORED


def test_a_withdrawn_phase_meets_no_criterion(landed: Landed) -> None:
    _join_milestone(landed.project)
    _sibling(landed.project, "dropped", 3, "withdrawn", met=SHIPS)

    report = landed.close(landed.states()).milestone

    assert report is not None
    assert report.unmet == (SHIPS, DOCUMENTED)
