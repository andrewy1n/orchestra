"""The plan reads the pinned research of the origin ideas and the blueprint carries the pins."""

from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import create
from deliver_run_support import Call, FakeRunner
from deliver_support import EFFORT, PHASE
from test_plan_write import PASS, phase_record, reply, run, world

from orchestra.canon.errors import StoreError
from orchestra.canon.project import Project
from orchestra.canon.sections import body_section
from orchestra.canon.types import JsonObject, Record
from orchestra.composer import idea as ideas
from orchestra.composer.records import IDEA
from orchestra.conductor.phases.progress.blueprint_check import (
    blueprint_notices,
    blueprint_problems,
)
from orchestra.score.planning.artifact_records import publish
from orchestra.score.planning.artifacts import load_verified_blueprint_artifacts
from orchestra.score.planning.blueprint import (
    compute_contract_sha256,
    current_blueprint_record,
    read_blueprint,
)
from orchestra.stage import plan_write

EARLY = "2000-01-01T00:00:00+00:00"
LATE = "2099-01-01T00:00:00+00:00"
FIRST = b"# Findings v1\n"
SECOND = b"# Findings v2\n"
OUTLINE_TAIL = "\n## Requires\n\nnone\n\n## Provides\n\nnone\n"


def revisions(project: Project, repo: Path) -> tuple[str, str]:
    path = repo / "research.md"
    first = publish(project, "research", path, FIRST)["id"]
    second = publish(project, "research", path, SECOND, supersedes=first)["id"]
    return first, second


def with_milestone(project: Project) -> None:
    create(
        project,
        "score:milestone",
        "m",
        {"title": "M", "effort": EFFORT, "ordinal": 1},
        "## Goal\n\nBuild the plan.\n\n## Exit criteria\n\nIt works.",
    )
    phase = phase_record(project)
    project.supersede(
        phase["id"],
        payload={**phase["payload"], "milestone": "m"},
        body=phase.get("body", "") + OUTLINE_TAIL,
    )


def origin(project: Project, pin: str, **target: str) -> None:
    ideas.open_idea(
        project, "Why", problem="PROBLEM-TEXT", success="SUCCESS-TEXT", question="QUESTION-TEXT"
    )
    ideas.research(project, "why", [pin])
    ideas.promote(project, "why", **target)


def answer(calls: list[Call]):
    def behave(call: Call) -> str:
        calls.append(call)
        return PASS if call.role == "review" else reply()

    return behave


def stamp(project: Project, record: Record, when: str) -> Record:
    store, _ = project._session()
    return store.write_record({**record, "recorded_at": when}, expected_revision=record["revision"])


def test_a_phase_origin_is_planned_from_the_pinned_revision_and_a_newer_one_is_reported(
    tmp_path: Path,
) -> None:
    project, repo = world(tmp_path)
    first, second = revisions(project, repo)
    origin(project, first, phase=PHASE)
    calls: list[Call] = []

    outcome = run(project, repo, FakeRunner(answer(calls)))

    assert outcome.result == "planned"
    plan, review = calls[0], calls[-1]
    assert plan.role == "plan" and review.role == "review"
    for prompt in (plan.prompt,):
        assert "## Origin ideas" in prompt
        assert "PROBLEM-TEXT" in prompt and "SUCCESS-TEXT" in prompt and "QUESTION-TEXT" in prompt
    for prompt in (plan.prompt, review.prompt):
        assert "Findings v1" in prompt
        assert "Findings v2" not in prompt
        assert f"research ({first})" in prompt
    records = project.records()
    blueprint = current_blueprint_record(records, PHASE)
    assert blueprint is not None
    assert blueprint["payload"]["artifact_pins"] == [first]
    contract = body_section(blueprint.get("body", ""), "Contract")
    assert blueprint["payload"]["contract_sha256"] == compute_contract_sha256(
        contract, pinned_contents={first: FIRST}
    )
    assert blueprint["payload"]["contract_sha256"] != compute_contract_sha256(contract)
    loaded = load_verified_blueprint_artifacts(repo, read_blueprint(blueprint), project=project)
    assert [artifact.revision_id for artifact in loaded] == [first]
    assert outcome.fields["newer_revisions"] == [
        {"idea": "why", "pin": first, "subject": "research", "latest": second}
    ]
    assert blueprint_problems(records, PHASE, repo, project=project) == ()
    notices = blueprint_notices(records, PHASE, repo)
    assert any(f"{first} of research has a newer revision {second}" in line for line in notices)


def test_a_milestone_origin_is_planned_from_the_pinned_revision(tmp_path: Path) -> None:
    project, repo = world(tmp_path)
    with_milestone(project)
    first, second = revisions(project, repo)
    origin(project, first, milestone="m")
    calls: list[Call] = []

    outcome = run(project, repo, FakeRunner(answer(calls)))

    assert outcome.result == "planned", outcome.fields
    assert "QUESTION-TEXT" in calls[0].prompt
    assert "Findings v1" in calls[0].prompt and "Findings v2" not in calls[0].prompt
    blueprint = current_blueprint_record(project.records(), PHASE)
    assert blueprint is not None
    assert blueprint["payload"]["artifact_pins"] == [first]
    assert outcome.fields["newer_revisions"] == [
        {"idea": "why", "pin": first, "subject": "research", "latest": second}
    ]


def test_a_phase_with_no_origin_idea_gets_no_pins(tmp_path: Path) -> None:
    project, repo = world(tmp_path)
    calls: list[Call] = []
    outcome = run(project, repo, FakeRunner(answer(calls)))
    assert outcome.result == "planned"
    assert "Origin ideas" not in calls[0].prompt
    blueprint = current_blueprint_record(project.records(), PHASE)
    assert blueprint is not None and "artifact_pins" not in blueprint["payload"]
    assert outcome.fields["newer_revisions"] == []


def test_planning_stops_when_a_pinned_revision_cannot_be_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo = world(tmp_path)
    first, _ = revisions(project, repo)
    origin(project, first, phase=PHASE)
    before = project.records()

    def unreadable(self: Project, digest: str) -> bytes:
        raise StoreError(f"cannot read {digest}")

    monkeypatch.setattr(Project, "read_content", unreadable)
    runner = FakeRunner(lambda call: pytest.fail("no job may start"))
    with pytest.raises(plan_write.PlanRefused, match="pinned research cannot be read"):
        run(project, repo, runner)
    assert not runner.calls
    assert project.records() == before


def test_a_change_to_an_origin_idea_during_planning_stops_the_write(tmp_path: Path) -> None:
    project, repo = world(tmp_path)
    first, _ = revisions(project, repo)
    origin(project, first, phase=PHASE)

    def behave(call: Call) -> str:
        if call.role == "plan":
            current = project.find(IDEA, "why")
            assert current is not None
            project.supersede(current["id"], body=(current.get("body") or "") + "\nMore.\n")
        return PASS if call.role == "review" else reply()

    outcome = run(project, repo, FakeRunner(behave))
    assert outcome.fields["reason"] == "records-changed"
    assert current_blueprint_record(project.records(), PHASE) is None


def planned(tmp_path: Path) -> tuple[Project, Path, str]:
    project, repo = world(tmp_path)
    first, _ = revisions(project, repo)
    assert run(project, repo, FakeRunner(answer([]))).result == "planned"
    return project, repo, first


def raw_promotion(project: Project, pin: str, **target: str) -> Record:
    body = "# Why\n\n## Problem\n\nP\n\n## Success\n\nS\n"
    payload: JsonObject = {"status": "promoted", "effort": EFFORT, "artifact_pins": [pin], **target}
    return project.create(record_type=IDEA, subject="why", payload=payload, body=body)


def test_a_raw_promotion_after_planning_is_a_notice(tmp_path: Path) -> None:
    project, repo, pin = planned(tmp_path)
    stamp(project, raw_promotion(project, pin, phase=PHASE), LATE)
    records = project.records()
    assert blueprint_problems(records, PHASE, repo, project=project) == ()
    assert any(
        f"origin idea why pins {pin}, which the blueprint lacks" in line
        for line in blueprint_notices(records, PHASE, repo)
    )


def test_a_pin_that_the_blueprint_lacks_blocks_when_the_records_are_older(tmp_path: Path) -> None:
    project, repo, pin = planned(tmp_path)
    stamp(project, raw_promotion(project, pin, phase=PHASE), EARLY)
    problems = blueprint_problems(project.records(), PHASE, repo, project=project)
    assert problems == (f"blueprint: origin idea why pins {pin}, which the blueprint lacks",)
    assert not any(
        "origin idea" in line for line in blueprint_notices(project.records(), PHASE, repo)
    )


def test_joining_a_milestone_that_has_such_an_idea_is_a_notice(tmp_path: Path) -> None:
    project, repo, pin = planned(tmp_path)
    create(
        project,
        "score:milestone",
        "m",
        {"title": "M", "effort": EFFORT, "ordinal": 1},
        "## Goal\n\nBuild the plan.\n\n## Exit criteria\n\nIt works.",
    )
    stamp(project, raw_promotion(project, pin, milestone="m"), EARLY)
    records = project.records()
    assert blueprint_problems(records, PHASE, repo, project=project) == ()
    phase = phase_record(project)
    joined = project.supersede(
        phase["id"],
        payload={**phase["payload"], "milestone": "m"},
        body=phase.get("body", "") + OUTLINE_TAIL,
    )["record"]
    stamp(project, joined, LATE)
    records = project.records()
    assert blueprint_problems(records, PHASE, repo, project=project) == ()
    assert any(
        f"origin idea why pins {pin}" in line for line in blueprint_notices(records, PHASE, repo)
    )
