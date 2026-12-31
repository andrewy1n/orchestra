"""The idea record, its optional sections and pins, and the one stage function."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort

from orchestra.canon.errors import RecordShapeError
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.validation import ValidationError
from orchestra.composer.records import (
    IDEA,
    idea_stage,
    idea_target_lifecycle,
    read_idea,
    read_idea_stage,
)
from orchestra.score.planning.artifact_records import publish


@pytest.fixture
def project(tmp_path: Path) -> Project:
    return make_project(tmp_path / "repo")


def revision(project: Project, subject: str = "research") -> str:
    path = project.project_root / f"{subject}.md"
    return publish(project, subject, path, b"# Findings\n")["id"]


def body(title: str = "Idea", **sections: str) -> str:
    parts = [f"# {title}"]
    parts.extend(f"## {name.capitalize()}\n\n{text}" for name, text in sections.items())
    return "\n\n".join(parts)


def stored(payload: JsonObject, text: str = "# Idea", subject: str = "idea") -> Record:
    return {
        "id": f"rec-{subject}",
        "record_type": IDEA,
        "subject": subject,
        "payload": payload,
        "body": text,
        "lifecycle_state": "active",
        "relationships": {},
        "revision": "sha256:" + "0" * 64,
        "recorded_at": "2026-01-01T00:00:00+00:00",
    }


def test_a_rough_idea_with_only_a_title_is_valid(project: Project) -> None:
    record = project.create(record_type=IDEA, subject="rough", payload={"status": "open"})
    assert record["payload"] == {"status": "open"}
    assert project.validate() == []


def test_an_idea_needs_no_kind_and_a_stored_kind_stays_valid(project: Project) -> None:
    project.create(record_type=IDEA, subject="no-kind", payload={"status": "open"}, body="# A")
    project.create(record_type=IDEA, subject="kind", payload={"status": "open", "kind": "evaluate"})
    project.create(
        record_type=IDEA, subject="old", payload={"status": "promoted", "kind": "repair"}
    )
    assert project.validate() == []


def test_each_section_is_optional_and_read_by_name(project: Project) -> None:
    text = body(problem="Slow.", success="Fast.", question="Why?", answer="Cache.")
    project.create(record_type=IDEA, subject="full", payload={"status": "open"}, body=text)
    idea = read_idea(project.resolve(IDEA, "full"))
    assert (idea.problem, idea.success, idea.question, idea.answer) == (
        "Slow.",
        "Fast.",
        "Why?",
        "Cache.",
    )
    only_problem = stored({"status": "open"}, body(problem="Slow."))
    assert read_idea(only_problem).success == ""


def test_pins_list_exact_artifact_revisions(project: Project) -> None:
    first = revision(project)
    record = project.create(
        record_type=IDEA, subject="pinned", payload={"status": "open", "artifact_pins": [first]}
    )
    assert read_idea(record).artifact_pins == (first,)


def test_validation_refuses_a_repeated_pin(project: Project) -> None:
    first = revision(project)
    with pytest.raises(ValidationError, match="more than once"):
        project.create(
            record_type=IDEA,
            subject="twice",
            payload={"status": "open", "artifact_pins": [first, first]},
        )


def test_validation_refuses_a_pin_that_is_not_an_artifact_revision(project: Project) -> None:
    seed_effort(project)
    phase = project.resolve("score:phase", "p1")
    for pin in (phase["id"], "no-such-record"):
        with pytest.raises(ValidationError, match="score:artifact"):
            project.create(
                record_type=IDEA,
                subject="bad-pin",
                payload={"status": "open", "artifact_pins": [pin]},
            )


def test_validation_refuses_a_milestone_on_an_idea_that_is_not_promoted(project: Project) -> None:
    seed_effort(project)
    create(project, "score:milestone", "m1", {"title": "M", "ordinal": 1, "effort": "alpha"})
    with pytest.raises(ValidationError, match="must be promoted"):
        project.create(
            record_type=IDEA,
            subject="early",
            payload={"status": "open", "milestone": "m1"},
            body=body(problem="P", success="S"),
        )


def test_validation_refuses_an_idea_that_names_a_phase_and_a_milestone(project: Project) -> None:
    seed_effort(project)
    create(project, "score:milestone", "m1", {"title": "M", "ordinal": 1, "effort": "alpha"})
    with pytest.raises(ValidationError, match="phase or a milestone, not both"):
        project.create(
            record_type=IDEA,
            subject="both",
            payload={"status": "promoted", "phase": "p1", "milestone": "m1", "effort": "alpha"},
            body=body(problem="P", success="S"),
        )


def test_a_milestone_idea_needs_problem_and_success_text(project: Project) -> None:
    seed_effort(project)
    create(project, "score:milestone", "m1", {"title": "M", "ordinal": 1, "effort": "alpha"})
    payload: JsonObject = {"status": "promoted", "milestone": "m1", "effort": "alpha"}
    with pytest.raises(ValidationError, match="needs Success text"):
        project.create(record_type=IDEA, subject="thin", payload=payload, body=body(problem="P"))
    project.create(
        record_type=IDEA, subject="whole", payload=payload, body=body(problem="P", success="S")
    )
    project.create(
        record_type=IDEA, subject="legacy", payload={"status": "promoted", "phase": "p1"}
    )


def test_the_reason_answered_needs_a_question_an_answer_and_a_pin(project: Project) -> None:
    pin = revision(project)
    closed: JsonObject = {"status": "dismissed", "dismissed_reason": "answered"}
    for missing, payload, text in (
        ("a question", {**closed, "artifact_pins": [pin]}, body(answer="A")),
        ("an answer", {**closed, "artifact_pins": [pin]}, body(question="Q")),
        ("a pin", closed, body(question="Q", answer="A")),
    ):
        with pytest.raises(ValidationError, match=f"answered needs.*{missing}"):
            project.create(record_type=IDEA, subject="x", payload=payload, body=text)
    project.create(
        record_type=IDEA,
        subject="done",
        payload={**closed, "artifact_pins": [pin]},
        body=body(question="Q", answer="A"),
    )


def test_an_open_idea_still_refuses_the_kind_repair_and_the_label_flake(project: Project) -> None:
    refused: list[JsonObject] = [
        {"status": "open", "kind": "repair"},
        {"status": "open", "labels": ["flake"]},
    ]
    for payload in refused:
        with pytest.raises(ValidationError, match="orchestra repair open"):
            project.create(record_type=IDEA, subject="refused", payload=payload)


@pytest.mark.parametrize(
    ("payload", "text", "stage"),
    [
        ({"status": "open"}, "# T", "rough"),
        ({"status": "open"}, body(problem="P"), "rough"),
        ({"status": "open"}, body(success="S"), "rough"),
        ({"status": "open"}, body(problem="P", success="S"), "ready"),
        ({"status": "open"}, body(problem="P", success="S", question="Q"), "research"),
        ({"status": "open"}, body(question="Q"), "research"),
        (
            {"status": "open", "artifact_pins": ["a"]},
            body(problem="P", success="S", question="Q"),
            "ready",
        ),
        ({"status": "open", "artifact_pins": ["a"]}, body(problem="P", question="Q"), "rough"),
        ({"status": "open", "artifact_pins": ["a"]}, "# T", "rough"),
        ({"status": "promoted", "phase": "p1"}, body(problem="P", success="S"), "promoted"),
        ({"status": "promoted", "milestone": "m1"}, "# T", "promoted"),
        (
            {"status": "dismissed", "dismissed_reason": "answered", "artifact_pins": ["a"]},
            body(question="Q", answer="A"),
            "answered",
        ),
        ({"status": "dismissed", "dismissed_reason": "wont-do"}, "# T", "dismissed"),
        (
            {"status": "dismissed", "dismissed_reason": "unrecorded"},
            body(question="Q"),
            "dismissed",
        ),
    ],
)
def test_the_stage_comes_from_one_function(payload: JsonObject, text: str, stage: str) -> None:
    record = stored(payload, text)
    assert read_idea_stage(record) == stage
    assert idea_stage(read_idea(record)) == stage


def test_the_stage_matches_the_shared_case_file() -> None:
    path = Path(__file__).with_name("idea_stage_cases.json")
    for item in json.loads(path.read_text()):
        payload: JsonObject = {"status": item["status"]}
        if item["pins"]:
            payload["artifact_pins"] = ["rec-pin"]
        text = body(problem=item["problem"], success=item["success"], question=item["question"])
        record = stored(payload, text)
        assert idea_stage(read_idea(record)) == item["stage"]
        assert read_idea_stage(record) == item["stage"]


def test_a_record_that_cannot_be_read_gives_an_error_that_names_it() -> None:
    with pytest.raises(RecordShapeError, match="rec-broken"):
        read_idea_stage(stored({"status": 3}, subject="broken"))
    with pytest.raises(RecordShapeError, match="rec-unknown"):
        read_idea_stage(stored({"status": "answered"}, subject="unknown"))
    with pytest.raises(RecordShapeError, match="rec-pins"):
        read_idea_stage(stored({"status": "open", "artifact_pins": "a"}, subject="pins"))


def test_an_idea_with_a_milestone_takes_the_state_of_its_phases() -> None:
    idea = read_idea(stored({"status": "promoted", "milestone": "m1"}))

    def phase(slug: str, state: str, milestone: str | None) -> Record:
        payload: JsonObject = {"title": slug, "ordinal": 1, "effort": "e"}
        if milestone:
            payload["milestone"] = milestone
        return {**stored(payload, subject=slug), "lifecycle_state": state}

    phases = {
        "a": phase("a", "done", "m1"),
        "b": phase("b", "planned", "m1"),
        "c": phase("c", "in_progress", "other"),
    }
    assert idea_target_lifecycle(idea, phases) == "planned"
    phases["b"] = phase("b", "done", "m1")
    assert idea_target_lifecycle(idea, phases) == "done"
    phases["a"] = phase("a", "in_progress", "m1")
    assert idea_target_lifecycle(idea, phases) == "in_progress"
