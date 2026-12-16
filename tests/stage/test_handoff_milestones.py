from __future__ import annotations

import os
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from conductor_support import make_landed

from orchestra import cli
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.stage.handoff import hook_handoff_sections
from orchestra.views import render as views
from tests.stage.test_hooks import HOOK_BUDGET, claude_context, effort_sections


@pytest.fixture(autouse=True)
def baseline_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ORCHESTRA_BASELINE_DIR", str(tmp_path / "baselines"))
    monkeypatch.delenv("CANON_STORE", raising=False)


@pytest.fixture
def repo(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "repo")
    seed_effort(project, "alpha")
    return project


@pytest.fixture
def gh_calls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "gh-bin"
    directory.mkdir()
    calls = directory / "calls"
    script = directory / "gh"
    script.write_text(f'#!/bin/sh\necho "$@" >> "{calls}"\nexit 1\n', encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ['PATH']}")
    return calls


def _milestone(
    project: Project,
    subject: str,
    ordinal: int = 1,
    criteria: tuple[str, ...] = ("It ships.",),
    effort: str = "alpha",
) -> Record:
    listed = "\n".join(f"- {item}" for item in criteria)
    return create(
        project,
        "score:milestone",
        subject,
        {"title": f"Title of {subject}", "ordinal": ordinal, "effort": effort},
        f"## Goal\n\no\n\n## Exit criteria\n\n{listed}\n",
    )


def _outcome(landed: str, deferred: str, met: str = "") -> str:
    return (
        f"## Outcome\n\n### Landed\n\n{landed}\n\n### Deviations\n\nNo deviation here.\n\n"
        f"### Deferred\n\n{deferred}\n\n### Met exit criteria\n\n{met}\n"
    )


def _phase(
    project: Project,
    subject: str,
    milestone: str = "",
    *,
    done: bool = False,
    body: str = "",
    effort: str = "alpha",
) -> Record:
    payload = {"title": f"Title of {subject}", "ordinal": 2, "effort": effort}
    if milestone:
        payload["milestone"] = milestone
    sections = f"## Problem\n\np\n\n## Approach\n\na\n\n## Exit criteria\n\n- c\n\n{body}"
    record = create(project, "score:phase", subject, payload, sections)
    if done:
        record = project.update(record["id"], transition="in_progress")
        record = project.update(record["id"], transition="done")
    return record


def _command(
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    *args: str,
) -> str:
    monkeypatch.chdir(project.project_root)
    capsys.readouterr()
    assert cli.main(["handoff", *args]) == 0
    return capsys.readouterr().out


def _seed_milestones(project: Project) -> None:
    _milestone(project, "building", ordinal=2)
    _phase(project, "built", "building", done=True)
    _phase(project, "to-build", "building")
    _milestone(project, "short-of-criteria", ordinal=1, criteria=("It ships.", "It is fast."))
    _phase(
        project,
        "shipped",
        "short-of-criteria",
        done=True,
        body=_outcome("- Shipped the thing.", "- Speed waits.", "- It ships."),
    )
    _milestone(project, "all-met", ordinal=3, criteria=("It is documented.",))
    _phase(
        project,
        "documented",
        "all-met",
        done=True,
        body=_outcome("- Wrote docs.", "- Nothing.", "- It is documented."),
    )
    _milestone(project, "never-marked", ordinal=4)
    _phase(project, "old-work", "never-marked", done=True)
    withdrawn = _milestone(project, "dropped", ordinal=5)
    _phase(project, "dropped-phase", "dropped")
    project.update(withdrawn["id"], transition="withdrawn")


def test_handoff_lists_open_milestones_with_phase_progress(
    repo: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _seed_milestones(repo)

    text = _command(repo, monkeypatch, capsys)

    block = text.split("### Milestones\n")[1].split("\n\n")[0].splitlines()
    assert [line.split(" _(id: ")[0] for line in block] == [
        "- **short-of-criteria**: Title of short-of-criteria; 1/1 phases done",
        "- **building**: Title of building; 1/2 phases done",
    ]
    assert text.index("### Goal") < text.index("### Milestones")
    assert "### Position" not in text


def test_handoff_prints_landed_and_deferred_of_the_three_latest_done_phases_with_an_outcome(
    repo: Project,
) -> None:
    stamps: dict[str, str] = {}
    for day, name in enumerate(("oldest", "older", "newer", "newest"), start=1):
        record = _phase(
            repo, name, done=True, body=_outcome(f"- Landed {name}.", f"- Deferred {name}.")
        )
        stamps[record["id"]] = f"2026-01-0{day}T00:00:00+00:00"
    bare = _phase(repo, "no-outcome", done=True)
    stamps[bare["id"]] = "2026-01-09T00:00:00+00:00"
    open_phase = _phase(repo, "not-done", body=_outcome("- Landed early.", "- Deferred early."))
    stamps[open_phase["id"]] = "2026-01-09T00:00:00+00:00"
    records = views.load_records(repo)
    for record in records:
        record["recorded_at"] = stamps.get(record["id"], record["recorded_at"])

    text = views.render_view(views.HANDOFF, records)

    section = text.split("### Recent Outcomes\n")[1]
    headings = [line for line in section.splitlines() if line.startswith("#### ")]
    assert [line.split(":")[0] for line in headings] == ["#### newest", "#### newer", "#### older"]
    for name in ("newest", "newer", "older"):
        assert f"**Landed**\n\n- Landed {name}." in section
        assert f"**Deferred**\n\n- Deferred {name}." in section
    assert "oldest" not in section
    assert "Landed early" not in text
    assert "No deviation here." not in text


def test_handoff_keeps_each_efforts_milestones_and_outcomes_apart(
    repo: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seed_effort(repo, "bravo", phase="bravo-p1")
    _milestone(repo, "bravo-goal", effort="bravo")
    _phase(repo, "bravo-open", "bravo-goal", effort="bravo")
    _phase(repo, "bravo-done", done=True, body=_outcome("- B.", "- C."), effort="bravo")

    alpha = _command(repo, monkeypatch, capsys, "--effort", "alpha")
    bravo = _command(repo, monkeypatch, capsys, "--effort", "bravo")

    assert "bravo" not in alpha
    assert "**bravo-goal**" in bravo
    assert "#### bravo-done" in bravo


def test_handoff_hides_milestones_and_outcomes_of_a_closed_effort(
    repo: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _seed_milestones(repo)
    goal = repo.resolve("score:effort", "alpha")
    repo.supersede(goal["id"], payload={**goal["payload"], "status": "closed"})

    text = _command(repo, monkeypatch, capsys)

    assert "### Milestones" not in text
    assert "### Recent Outcomes" not in text


def test_handoff_lists_a_milestone_that_has_no_live_phase(
    repo: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _milestone(repo, "not-started", ordinal=1)
    _milestone(repo, "restarting", ordinal=2)
    abandoned = _phase(repo, "abandoned", "restarting")
    repo.update(abandoned["id"], transition="withdrawn")

    text = _command(repo, monkeypatch, capsys)

    block = text.split("### Milestones\n")[1].split("\n\n")[0].splitlines()
    assert [line.split(" _(id: ")[0] for line in block] == [
        "- **not-started**: Title of not-started; 0/0 phases done",
        "- **restarting**: Title of restarting; 0/0 phases done",
    ]


def test_handoff_and_status_count_a_landed_pull_request_without_calling_gh(
    repo: Project,
    gh_calls: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    phase = _phase(repo, "landed")
    repo.update(phase["id"], transition="in_progress")
    create(
        repo,
        "conductor:landing",
        "landed",
        {
            "phase": "landed",
            "effort": "alpha",
            "number": 7,
            "url": "https://github.com/o/r/pull/7",
            "head_sha": "abc",
            "result": "success",
        },
    )

    text = _command(repo, monkeypatch, capsys)
    assert cli.main(["status", "--count"]) == 0

    assert "Check PR #7" in text
    assert capsys.readouterr().out.strip() == "1"
    assert not gh_calls.exists()


def test_hook_shows_one_line_for_each_open_milestone_and_no_outcome_text(
    repo: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _seed_milestones(repo)

    ctx = claude_context(repo, monkeypatch, capsys)

    block = effort_sections(ctx)["alpha"].split("### Milestones\n")[1].split("\n\n")[0]
    assert block.splitlines() == [
        "- **short-of-criteria**: Title of short-of-criteria; 1/1 phases done",
        "- **building**: Title of building; 1/2 phases done",
    ]
    for absent in ("Recent Outcomes", "Shipped the thing", "Speed waits", "### Position"):
        assert absent not in ctx


def test_hook_stays_within_its_size_limit_with_many_open_milestones(
    repo: Project, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    efforts = [f"effort-{n}" for n in range(12)]
    for effort in efforts:
        seed_effort(repo, effort, phase=f"{effort}-p1")
        for n in range(12):
            subject = f"{effort}-milestone-{n}"
            _milestone(repo, subject, ordinal=n, effort=effort)
            _phase(repo, f"{subject}-phase", subject, effort=effort)
    records = views.load_records(repo)
    assert sum(len(text) for _, text in hook_handoff_sections(records)) > HOOK_BUDGET

    ctx = claude_context(repo, monkeypatch, capsys)

    assert len(ctx) <= HOOK_BUDGET
    shown = effort_sections(ctx)
    included = [name for name in efforts if name in shown]
    assert included
    for name in included:
        assert shown[name].count("phases done") == 12
    omitted = next(line for line in ctx.splitlines() if line.startswith("Not shown:"))
    assert all(name in omitted for name in efforts if name not in shown)


def test_handoff_and_hook_do_not_call_gh(
    repo: Project,
    gh_calls: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _seed_milestones(repo)

    _command(repo, monkeypatch, capsys)
    claude_context(repo, monkeypatch, capsys)

    assert not gh_calls.exists()


def test_handoff_does_not_call_gh_for_a_landed_phase(
    tmp_path: Path,
    gh_calls: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    landed = make_landed(tmp_path, shared_repo=True)

    _command(landed.project, monkeypatch, capsys)

    assert not gh_calls.exists()
