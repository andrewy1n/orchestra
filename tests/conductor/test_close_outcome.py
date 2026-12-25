from __future__ import annotations

import json
import shlex
from pathlib import Path

import pytest
from canon_support import create
from conductor_support import CLOSE_PHASE as PHASE
from conductor_support import Landed, fake_gh_on_path, make_landed

from orchestra.canon.cli import main as canon_main
from orchestra.canon.project import Project
from orchestra.cli import main
from orchestra.score.planning.milestone import Criterion, MilestoneReport, phase_outcome
from orchestra.tools import Git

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
        f"## Outcome\n\n### Landed\n\n- work\n\n### Deviations\n\nnone\n{section}"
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
    assert "canon update --type score:phase --id" in refusal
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


def _close_json(landed: Landed, monkeypatch: pytest.MonkeyPatch) -> int:
    fake_gh_on_path(landed.repo.parent / "bin", monkeypatch, landed, "MERGED")
    return main(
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


def test_close_reports_a_broken_provides_mark(
    landed: Landed, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    phase = landed.project.resolve("score:phase", PHASE)
    body = "## Provides\n\n- Fact.\n\n" + _body() + "\n### Provides\n\n- broken: Fact.\n"
    landed.project.update(phase["id"], body=body + "\n\n## Landing\n")

    assert _close_json(landed, monkeypatch) == 0
    assert json.loads(capsys.readouterr().out)["provides"] == [
        {"line": "Fact.", "confirmed": False}
    ]


@pytest.mark.parametrize(
    ("deviations", "provides", "problem"),
    [
        ("### Deviations\n\n- Untagged\n", "", "untagged deviation"),
        ("### Deviations\n\nnone\n", "## Provides\n\nFact.\n\n", "missing Provides mark"),
        ("", "", "no ### Deviations"),
    ],
)
def test_close_refuses_invalid_outcomes_without_mutations(
    landed: Landed,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    deviations: str,
    provides: str,
    problem: str,
) -> None:
    phase = landed.project.resolve("score:phase", PHASE)
    body = provides + _body().split("### Deviations")[0] + deviations
    landed.project.update(phase["id"], body=body + "\n\n## Landing\n")
    before = landed.project.records()

    assert _close_json(landed, monkeypatch) == 1
    assert problem in capsys.readouterr().err
    assert landed.project.records() == before
    assert landed.phase_tree.is_dir()
    assert landed.task_tree.is_dir()
    assert Git(landed.repo).branch_tip(f"phase/{PHASE}") == landed.head
    assert Git(landed.repo).branch_tip(f"task/{PHASE}/a") == landed.head


def test_done_phase_accepts_an_old_untagged_outcome(landed: Landed) -> None:
    phase = landed.project.resolve("score:phase", PHASE)
    old = _body().replace("### Deviations\n\nnone", "### Deviations\n\nUntagged.")
    phase = landed.project.update(
        phase["id"], transition="in_progress", body=old + "\n\n## Landing\n"
    )
    landed.project.update(phase["id"], transition="done")

    assert landed.close(landed.states()).ready


def test_the_command_that_close_prints_keeps_the_phase_in_progress(
    landed: Landed, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    phase = landed.project.resolve("score:phase", PHASE)
    untagged = _body().replace("### Deviations\n\nnone", "### Deviations\n\nUntagged.")
    landed.project.update(phase["id"], transition="in_progress", body=untagged + "\n\n## Landing\n")
    [refusal] = landed.close(landed.states()).refusals
    command = shlex.split(refusal.split("Correct the phase body with canon ", 1)[1])
    corrected = tmp_path / "phase-body.md"
    corrected.write_text(untagged.replace("Untagged.", "[code] Tagged.") + "\n\n## Landing\n")
    command[command.index("<phase-body.md>")] = str(corrected)
    monkeypatch.chdir(landed.project.project_root)

    assert canon_main(command) == 0
    assert landed.project.resolve("score:phase", PHASE)["lifecycle_state"] == "in_progress"
    assert landed.close(landed.states()).ready
