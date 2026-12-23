from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from conftest import git

from dashboard.backend.phase import load_phase_detail
from dashboard.backend.progress import RequirementProgress
from dashboard.backend.server import service
from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.conductor.phases.progress.phase_progress import blueprint_phase_requirements
from orchestra.conductor.verification.requirements import BlueprintRequirement
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.score.planning.phase import current_phase_model

EFFORT = "alpha"
PHASE = "p1"
POLICY = """\
[verify.unit]
runner = ["true", "{tests}", "{report}"]

[checks.tests]
kind = "dynamic"
command = "true"

[checks.review]
kind = "review"
plugin = "review"

[levels.phase]
trigger = "phase-verify"
budget = 60
checks = ["tests", "review"]
"""
CONTRACT = "## Contract\n\n- **R1:** One.\n- **R2:** Two.\n\n## Implementation Plan\n\nBuild.\n"
RECORD_TYPES = {
    "score:effort",
    "score:phase",
    "score:blueprint",
    "score:work-item",
    "tuner:check-run",
    "conductor:landing",
}


@pytest.fixture
def project(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "repo")
    root = project.project_root
    (root / "orchestra.toml").write_text(POLICY, encoding="utf-8")
    git(root, "add", "orchestra.toml")
    git(root, "commit", "-qm", "base")
    git(root, "branch", "-M", "main")
    git(root, "worktree", "add", "-q", "-b", f"phase/{PHASE}", str(root / ".worktrees" / PHASE))
    seed_effort(project, EFFORT, PHASE)
    create(
        project,
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "general",
            "requirements": ["R1", "R2"],
            "protected_paths": [],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(body_sections(CONTRACT)["Contract"]),
        },
        CONTRACT,
    )
    phase = project.resolve("score:phase", PHASE)
    project.update(phase["id"], transition="in_progress")
    return project


def _item(project: Project, subject: str, requirement: str, state: str = "planned") -> None:
    item = create(
        project,
        "score:work-item",
        subject,
        {
            "title": subject,
            "assignee": "agent",
            "effort": EFFORT,
            "phase": PHASE,
            "requirements": [requirement],
        },
    )
    steps = {"planned": (), "in_progress": ("in_progress",), "done": ("in_progress", "done")}
    for step in steps[state]:
        item = project.update(item["id"], transition=step)


def _pass_gate(project: Project) -> None:
    head = git(project.project_root / ".worktrees" / PHASE, "rev-parse", "HEAD").stdout.strip()
    for check, method in (("tests", "check"), ("review", "review")):
        create(
            project,
            "tuner:check-run",
            f"{PHASE}-{check}",
            {
                "phase": PHASE,
                "criterion_id": f"{PHASE}-{check}",
                "check": check,
                "revision": head,
                "result": "pass",
                "effort": EFFORT,
                "method": method,
                "evidence_kind": "review" if method == "review" else "integration",
                "signed_by": "",
                "runner": "orchestra",
            },
        )


def _landing(project: Project, result: str) -> None:
    create(
        project,
        "conductor:landing",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "number": 7,
            "url": "https://github.com/o/r/pull/7",
            "head_sha": "a" * 40,
            "result": result,
        },
    )


def _finish_phase(project: Project) -> None:
    phase = project.resolve("score:phase", PHASE)
    project.update(phase["id"], transition="done")


def _add_landing_section(project: Project) -> None:
    phase = project.resolve("score:phase", PHASE)
    project.update(phase["id"], body=f"{phase.get('body') or ''}\n\n## Landing\n")


def _statuses(project: Project) -> dict[str, str]:
    return {name: row.status for name, row in _requirements(project).items()}


def _requirements(project: Project) -> dict[str, BlueprintRequirement]:
    records = project.records()
    assert {record["record_type"] for record in records} <= RECORD_TYPES
    phase = current_phase_model(PHASE, records)
    assert phase is not None
    return blueprint_phase_requirements(project, records, phase)


def test_requirements_without_started_work_are_not_started(project: Project) -> None:
    _item(project, "a", "R1")

    assert _requirements(project) == {
        "R1": BlueprintRequirement("R1", "not-started", ("a",)),
        "R2": BlueprintRequirement("R2", "not-started", ()),
    }


@pytest.mark.parametrize("other", ["planned", "in_progress"])
def test_a_started_requirement_with_unfinished_work_is_building(
    project: Project, other: str
) -> None:
    _item(project, "a", "R1", "done")
    _item(project, "b", "R1", other)
    _item(project, "c", "R2", "in_progress")

    assert _statuses(project) == {"R1": "building", "R2": "building"}
    assert _requirements(project)["R1"].work_items == ("a", "b")


def test_an_open_phase_with_a_missing_gate_term_reports_built(project: Project) -> None:
    _add_landing_section(project)
    _item(project, "a", "R1", "done")
    _item(project, "b", "R2", "done")

    assert _statuses(project) == {"R1": "built", "R2": "built"}


def test_an_unfinished_work_item_keeps_a_finished_requirement_unproven(project: Project) -> None:
    _add_landing_section(project)
    _item(project, "a", "R1", "done")
    _item(project, "b", "R2")
    _pass_gate(project)

    assert _statuses(project) == {"R1": "built", "R2": "not-started"}


def test_an_open_phase_with_every_gate_term_reports_proven(project: Project) -> None:
    _add_landing_section(project)
    _item(project, "a", "R1", "done")
    _item(project, "b", "R2", "done")
    _pass_gate(project)

    assert _statuses(project) == {"R1": "proven", "R2": "proven"}


def test_a_commit_after_review_drops_proven_back_to_built(project: Project) -> None:
    _add_landing_section(project)
    _item(project, "a", "R1", "done")
    _pass_gate(project)
    worktree = project.project_root / ".worktrees" / PHASE
    (worktree / "late.txt").write_text("late\n", encoding="utf-8")
    git(worktree, "add", "late.txt")
    git(worktree, "commit", "-qm", "late")

    assert _statuses(project) == {"R1": "built", "R2": "not-started"}


def test_an_open_phase_without_a_landing_section_reports_built(project: Project) -> None:
    _item(project, "a", "R1", "done")
    _pass_gate(project)

    assert _statuses(project) == {"R1": "built", "R2": "not-started"}


@pytest.mark.parametrize(
    ("results", "status"),
    [
        ((), "built"),
        (("fail",), "built"),
        (("success",), "proven"),
        (("success", "fail"), "proven"),
    ],
)
def test_a_done_phase_is_proven_by_any_successful_landing(
    project: Project, results: tuple[str, ...], status: str
) -> None:
    _item(project, "a", "R1", "done")
    _item(project, "b", "R2", "done")
    for result in results:
        _landing(project, result)
    _finish_phase(project)

    assert _statuses(project) == {"R1": status, "R2": status}


def test_a_done_phase_keeps_the_unbuilt_states(project: Project) -> None:
    _item(project, "a", "R1", "in_progress")
    _landing(project, "success")
    _finish_phase(project)

    assert _statuses(project) == {"R1": "building", "R2": "not-started"}


def test_a_phase_without_a_blueprint_has_no_blueprint_requirements(project: Project) -> None:
    create(project, "score:phase", "p2", {"title": "Two", "ordinal": 2, "effort": EFFORT})
    records = project.records()
    phase = current_phase_model("p2", records)
    assert phase is not None

    assert blueprint_phase_requirements(project, records, phase) == {}


@pytest.mark.parametrize("done", [False, True], ids=["open", "done"])
def test_the_phase_page_and_hub_count_proven_blueprint_requirements(
    project: Project, done: bool
) -> None:
    _item(project, "a", "R1", "done")
    _item(project, "b", "R2", "done" if done else "in_progress")
    if done:
        _landing(project, "success")
        _finish_phase(project)
    expected = (
        RequirementProgress(2, 2, "2 of 2 proven")
        if done
        else RequirementProgress(0, 2, "0 of 2 proven")
    )

    progress = load_phase_detail(project, EFFORT, PHASE).progress

    assert progress is not None
    assert progress.requirements == expected
    cards = [card.progress for card in service.Reader(project).hub().active_phases]
    assert [card.requirements.proven for card in cards if card] == ([] if done else [0])


def test_the_hub_preview_reads_requirement_text_from_the_contract(project: Project) -> None:
    _item(project, "a", "R1", "done")
    _item(project, "b", "R2", "in_progress")

    [card] = service.Reader(project).hub().active_phases

    assert [(row.id, row.text, row.met) for row in card.preview.requirements] == [
        ("R1", "One.", False),
        ("R2", "Two.", False),
    ]
    assert [(task.subject, task.status) for task in card.preview.tasks] == [
        ("a", "done"),
        ("b", "running"),
    ]
