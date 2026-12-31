"""The idea commands: open, research, answer, promote and dismiss."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from conftest import REPO_ROOT
from deliver_support import make_world

from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.composer import idea as ideas
from orchestra.composer.idea import IdeaError
from orchestra.composer.records import IDEA, read_idea, read_idea_stage
from orchestra.score.planning.artifact_records import publish

ORCHESTRA_CMD = [sys.executable, "-m", "orchestra.cli"]


def run_orchestra(store: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        dict.fromkeys([str(REPO_ROOT), *filter(None, [env.get("PYTHONPATH")])])
    )
    return subprocess.run(
        [*ORCHESTRA_CMD, *args], capture_output=True, text=True, cwd=str(store), env=env
    )


def _list_ideas(cli, *, subject: str | None = None) -> list[dict]:
    args = ["list", "--type", "composer:idea", "--state", "active", "--full"]
    if subject is not None:
        args.extend(["--subject", subject, "--exact-subject"])
    result = cli(*args)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)["records"]


@pytest.fixture
def project(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "repo")
    seed_effort(project)
    create(project, "score:milestone", "m1", {"title": "M", "ordinal": 1, "effort": "alpha"})
    create(project, "composer:area", "dash", {"title": "Dash"}, "## Scope\n\nx")
    return project


def revision(project: Project, subject: str = "research") -> str:
    path = project.project_root / f"{subject}.md"
    return publish(project, subject, path, f"# {subject}\n".encode())["id"]


def current(project: Project, subject: str) -> Record:
    record = project.find(IDEA, subject)
    assert record is not None
    return record


def ready(project: Project, subject: str = "idea", **payload: object) -> Record:
    return ideas.open_idea(project, subject, problem="Slow.", success="Fast.", **payload)  # type: ignore[arg-type]


def test_open_needs_only_a_title(project: Project) -> None:
    record = ideas.open_idea(project, "Capture Me")
    assert record["subject"] == "capture-me"
    assert record["payload"] == {"status": "open"}
    assert (record.get("body") or "").splitlines()[0] == "# Capture Me"
    assert read_idea_stage(record) == "rough"


def test_open_writes_the_sections_it_is_given(project: Project) -> None:
    record = ideas.open_idea(
        project,
        "Full",
        area="dash",
        source="chat",
        labels=["docs"],
        problem="Slow.",
        success="Fast.",
        question="Why?",
        body="Extra.",
    )
    assert record["payload"] == {
        "status": "open",
        "area": "dash",
        "source": "chat",
        "labels": ["docs"],
    }
    assert record.get("body") == (
        "# Full\n\n## Problem\n\nSlow.\n\n## Success\n\nFast.\n\n## Question\n\nWhy?\n\nExtra.\n"
    )
    assert read_idea_stage(record) == "research"


def test_open_refuses_a_title_whose_idea_exists(project: Project) -> None:
    ideas.open_idea(project, "Same Title")
    with pytest.raises(IdeaError, match="already exists"):
        ideas.open_idea(project, "Same Title")
    assert len([r for r in project.records() if r["record_type"] == IDEA]) == 1


def test_open_refuses_an_area_with_an_effort_and_a_heading_in_a_section(project: Project) -> None:
    with pytest.raises(IdeaError, match="either area or effort"):
        ideas.open_idea(project, "Both", area="dash", effort="alpha")
    with pytest.raises(IdeaError, match="heading"):
        ideas.open_idea(project, "Heading", problem="Text\n## Success\nmore")
    assert not [r for r in project.records() if r["record_type"] == IDEA]


def test_research_replaces_the_pins_of_an_open_idea(project: Project) -> None:
    first, second = revision(project, "one"), revision(project, "two")
    ideas.open_idea(project, "Q", question="Why?")
    assert read_idea_stage(current(project, "q")) == "research"
    ideas.research(project, "q", [first])
    assert read_idea(current(project, "q")).artifact_pins == (first,)
    assert read_idea_stage(current(project, "q")) == "rough"
    ideas.research(project, "q", [second])
    assert read_idea(current(project, "q")).artifact_pins == (second,)


def test_research_refuses_a_closed_idea_a_missing_revision_and_a_wrong_record(
    project: Project,
) -> None:
    pin = revision(project)
    phase = project.resolve("score:phase", "p1")
    ideas.open_idea(project, "Q")
    for bad in ("no-such-record", phase["id"]):
        with pytest.raises(IdeaError, match="not a score:artifact revision"):
            ideas.research(project, "q", [bad])
    with pytest.raises(IdeaError, match="at least one"):
        ideas.research(project, "q", [])
    with pytest.raises(IdeaError, match="more than once"):
        ideas.research(project, "q", [pin, pin])
    assert "artifact_pins" not in current(project, "q")["payload"]
    ideas.dismiss(project, "q", "wont-do")
    with pytest.raises(IdeaError, match="not open"):
        ideas.research(project, "q", [pin])


def test_answer_stores_the_answer_and_closes_the_idea_as_answered(project: Project) -> None:
    pin = revision(project)
    ideas.open_idea(project, "Q", problem="P", question="Why?")
    ideas.research(project, "q", [pin])
    record = ideas.answer(project, "q", "Because.")
    assert record["payload"]["status"] == "dismissed"
    assert record["payload"]["dismissed_reason"] == "answered"
    assert record["payload"]["artifact_pins"] == [pin]
    body = record.get("body") or ""
    assert body.endswith("## Answer\n\nBecause.\n")
    assert "## Question\n\nWhy?" in body
    assert read_idea_stage(record) == "answered"
    assert project.validate() == []


def test_answer_refuses_an_empty_answer_no_question_and_no_pin(project: Project) -> None:
    pin = revision(project)
    ideas.open_idea(project, "No Q", problem="P")
    ideas.research(project, "no-q", [pin])
    ideas.open_idea(project, "No Pin", question="Why?")
    ideas.open_idea(project, "Empty", question="Why?")
    ideas.research(project, "empty", [pin])
    with pytest.raises(IdeaError, match="no question"):
        ideas.answer(project, "no-q", "Text.")
    with pytest.raises(IdeaError, match="no pinned research"):
        ideas.answer(project, "no-pin", "Text.")
    with pytest.raises(IdeaError, match="answer is empty"):
        ideas.answer(project, "empty", "  \n")
    for subject in ("no-q", "no-pin", "empty"):
        assert current(project, subject)["payload"]["status"] == "open"
    ideas.answer(project, "empty", "Done.")
    with pytest.raises(IdeaError, match="not open"):
        ideas.answer(project, "empty", "Again.")


def test_answer_replaces_an_earlier_answer_section_in_place(project: Project) -> None:
    pin = revision(project)
    ideas.open_idea(project, "Q", question="Why?", body="## Answer\n\nOld.\n\n## Notes\n\nKeep.")
    ideas.research(project, "q", [pin])
    body = ideas.answer(project, "q", "New.").get("body") or ""
    assert "## Answer\n\nNew.\n\n## Notes\n\nKeep." in body
    assert "Old." not in body


def test_dismiss_takes_the_reasons_and_the_replacement_rule_that_apply_today(
    project: Project,
) -> None:
    ideas.open_idea(project, "Old")
    ideas.open_idea(project, "New")
    with pytest.raises(IdeaError, match="needs replaced_by"):
        ideas.dismiss(project, "old", "duplicate")
    with pytest.raises(IdeaError, match="only to duplicate or superseded"):
        ideas.dismiss(project, "old", "wont-do", "new")
    for reason in ("answered", "unrecorded", "made-up"):
        with pytest.raises(IdeaError, match="needs a reason"):
            ideas.dismiss(project, "old", reason)
    record = ideas.dismiss(project, "old", "duplicate", "new")
    assert record["payload"]["status"] == "dismissed"
    assert record["payload"]["replaced_by"] == "new"
    assert read_idea_stage(record) == "dismissed"
    with pytest.raises(IdeaError, match="not open"):
        ideas.dismiss(project, "old", "wont-do")
    assert read_idea(ideas.dismiss(project, "new", "obsolete")).dismissed_reason == "obsolete"


def test_promote_links_a_ready_idea_to_one_phase(project: Project) -> None:
    pin = revision(project)
    ideas.open_idea(
        project, "Go", area="dash", source="chat", problem="P", success="S", question="Q?"
    )
    ideas.research(project, "go", [pin])
    before = current(project, "go")
    record = ideas.promote(project, "go", phase="p1")
    payload = record["payload"]
    assert payload["status"] == "promoted"
    assert payload["phase"] == "p1"
    assert payload["effort"] == "alpha"
    assert payload["area"] == ""
    assert payload["artifact_pins"] == [pin]
    assert payload["source"] == "chat"
    assert record.get("body") == before.get("body")
    assert read_idea_stage(record) == "promoted"
    assert read_idea(record).area == ""
    assert project.validate() == []


def test_promote_links_a_ready_idea_to_one_milestone(project: Project) -> None:
    ideas.open_idea(project, "Go", effort="alpha", problem="P", success="S")
    record = ideas.promote(project, "go", milestone="m1")
    assert record["payload"]["milestone"] == "m1"
    assert record["payload"]["effort"] == "alpha"
    assert read_idea(record).phase == ""
    assert project.validate() == []


def test_promote_replaces_the_phase_or_milestone_that_the_idea_named_before(
    project: Project,
) -> None:
    project.create(
        record_type=IDEA,
        subject="named",
        payload={"status": "open", "phase": "p1"},
        body="# Named\n\n## Problem\n\nP\n\n## Success\n\nS\n",
    )
    after = ideas.promote(project, "named", milestone="m1")
    idea = read_idea(after)
    assert (idea.phase, idea.milestone) == ("", "m1")
    again = project.find(IDEA, "named")
    assert again is not None and again["id"] == after["id"]
    with pytest.raises(IdeaError, match="not open"):
        ideas.promote(project, "named", phase="p1")


def test_promote_names_every_cause_and_writes_nothing(project: Project) -> None:
    ideas.open_idea(project, "Bare", question="Why?")
    before = project.records()
    with pytest.raises(IdeaError) as error:
        ideas.promote(project, "bare", phase="missing")
    text = str(error.value)
    for cause in (
        "Problem is missing",
        "Success is missing",
        "the question is open",
        "phase missing is missing or withdrawn",
    ):
        assert cause in text
    with pytest.raises(IdeaError, match="milestone ghost is missing or withdrawn"):
        ideas.promote(project, "bare", milestone="ghost")
    with pytest.raises(IdeaError, match="name one phase or one milestone"):
        ideas.promote(project, "bare")
    assert project.records() == before


def test_promote_refuses_an_idea_that_is_not_open(project: Project) -> None:
    ready(project)
    ideas.dismiss(project, "idea", "wont-do")
    with pytest.raises(IdeaError, match="the idea is not open"):
        ideas.promote(project, "idea", phase="p1")


def test_promote_refuses_a_withdrawn_phase_and_milestone(project: Project) -> None:
    ready(project)
    project.update(project.resolve("score:phase", "p1")["id"], transition="withdrawn")
    project.update(project.resolve("score:milestone", "m1")["id"], transition="withdrawn")
    with pytest.raises(IdeaError, match="phase p1 is missing or withdrawn"):
        ideas.promote(project, "idea", phase="p1")
    with pytest.raises(IdeaError, match="milestone m1 is missing or withdrawn"):
        ideas.promote(project, "idea", milestone="m1")


def test_promote_refuses_pins_when_the_phase_already_has_a_blueprint(tmp_path: Path) -> None:
    project, _ = make_world(tmp_path)
    pin = revision(project)
    ideas.open_idea(project, "Pinned", problem="P", success="S", question="Q")
    ideas.research(project, "pinned", [pin])
    ideas.open_idea(project, "Plain", problem="P", success="S")
    with pytest.raises(IdeaError, match="phase ph already has a blueprint"):
        ideas.promote(project, "pinned", phase="ph")
    assert current(project, "pinned")["payload"]["status"] == "open"
    assert ideas.promote(project, "plain", phase="ph")["payload"]["phase"] == "ph"


def test_promote_refuses_pins_for_a_milestone_with_a_planned_phase(tmp_path: Path) -> None:
    project, _ = make_world(tmp_path)
    create(project, "score:milestone", "m1", {"title": "M", "ordinal": 1, "effort": "ef"})
    phase = project.resolve("score:phase", "ph")
    project.supersede(phase["id"], payload={"milestone": "m1"})
    pin = revision(project)
    ideas.open_idea(project, "Pinned", problem="P", success="S", question="Q")
    ideas.research(project, "pinned", [pin])
    with pytest.raises(IdeaError, match="phase ph already has a blueprint"):
        ideas.promote(project, "pinned", milestone="m1")
    project.update(project.resolve("score:phase", "ph")["id"], transition="in_progress")
    project.update(project.resolve("score:phase", "ph")["id"], transition="done")
    assert ideas.promote(project, "pinned", milestone="m1")["payload"]["milestone"] == "m1"


def test_cli_opens_and_dismisses_an_idea(store, cli):
    opened = run_orchestra(store, "idea", "open", "Capture Me", "--problem", "Slow.")
    assert opened.returncode == 0, opened.stdout + opened.stderr
    assert opened.stdout == "capture-me\n"
    (idea,) = _list_ideas(cli, subject="capture-me")
    assert idea["payload"] == {"status": "open"}
    assert idea["body"].splitlines()[0] == "# Capture Me"
    assert "## Problem\n\nSlow." in idea["body"]
    duplicate = run_orchestra(store, "idea", "open", "Capture Me")
    assert duplicate.returncode == 1
    assert "already exists" in duplicate.stderr
    refused = run_orchestra(store, "idea", "dismiss", "capture-me", "--reason", "duplicate")
    assert refused.returncode == 1
    assert "needs replaced_by" in refused.stderr
    done = run_orchestra(store, "idea", "dismiss", "capture-me", "--reason", "wont-do")
    assert done.returncode == 0, done.stdout + done.stderr
    assert _list_ideas(cli, subject="capture-me")[0]["payload"]["dismissed_reason"] == "wont-do"


def test_cli_refuses_the_reason_answered_and_an_unknown_idea(store):
    answered = run_orchestra(store, "idea", "dismiss", "x", "--reason", "answered")
    assert answered.returncode == 2
    assert "invalid choice: 'answered'" in answered.stderr
    unknown = run_orchestra(store, "idea", "promote", "x", "--phase", "p1")
    assert unknown.returncode == 1
    assert "no composer:idea" in unknown.stderr
    both = run_orchestra(store, "idea", "promote", "x", "--phase", "p", "--milestone", "m")
    assert both.returncode == 2


def test_edit_keeps_the_subject_and_the_other_body(project: Project) -> None:
    ideas.open_idea(
        project,
        "Keep me",
        area="dash",
        source="chat",
        labels=["docs"],
        problem="Old.",
        success="Done.",
        body="## Notes\n\nStay.\n",
    )
    record = current(project, "keep-me")
    after = ideas.edit_idea(
        project,
        "keep-me",
        title="New title",
        area="dash",
        problem="New.",
        success="Done.",
        question="",
        expected_revision=record["revision"],
    )
    parsed = read_idea(after)
    assert after["subject"] == "keep-me"
    assert parsed.text == "New title"
    assert parsed.source == "chat"
    assert parsed.labels == ("docs",)
    assert parsed.problem == "New."
    assert "## Notes" in (after.get("body") or "")
    assert (after.get("body") or "").splitlines()[0] == "# New title"


def test_edit_refuses_a_stale_revision_and_a_closed_idea(project: Project) -> None:
    ideas.open_idea(project, "Stale", problem="P", success="S")
    record = current(project, "stale")
    ideas.edit_idea(
        project,
        "stale",
        title="Stale",
        area="",
        problem="Changed.",
        success="S",
        question="",
        expected_revision=record["revision"],
    )
    with pytest.raises(ideas.IdeaConflict, match="changed"):
        ideas.edit_idea(
            project,
            "stale",
            title="Stale",
            area="",
            problem="Again.",
            success="S",
            question="",
            expected_revision=record["revision"],
        )
    ideas.dismiss(project, "stale", "obsolete")
    closed = current(project, "stale")
    with pytest.raises(IdeaError, match="not open"):
        ideas.edit_idea(
            project,
            "stale",
            title="Stale",
            area="",
            problem="P",
            success="S",
            question="",
            expected_revision=closed["revision"],
        )


def test_cli_answers_from_a_file(store, cli, tmp_path):
    result = run_orchestra(store, "idea", "answer", "x", "--text-file", str(tmp_path / "gone.md"))
    assert result.returncode == 1
    assert "No such file" in result.stderr
