from __future__ import annotations

import json

from test_roadmap_view import _create_area, _create_effort, _section, roadmap

PHASE_BODY = "## Problem\n\nP.\n\n## Approach\n\nA.\n\n## Exit criteria\n\nE.\n"


def _create(cli, record_type: str, subject: str, payload: dict, body: str | None = None) -> dict:
    args = [
        "create",
        "--type",
        record_type,
        "--subject",
        subject,
        "--payload",
        json.dumps(payload),
    ]
    if body is not None:
        args.extend(["--body", body])
    result = cli(*args)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)["record"]


def _place(cli, effort: str, area: str) -> dict:
    return _create(cli, "composer:placement", effort, {"area": area})


def _idea(cli, subject: str, **fields: str) -> dict:
    return _create(cli, "composer:idea", subject, {"kind": "deliver", **fields})


def _phase(cli, subject: str, effort: str, *transitions: str) -> None:
    record = _create(
        cli,
        "score:phase",
        subject,
        {"title": subject, "ordinal": 1, "effort": effort},
        PHASE_BODY,
    )
    for state in transitions:
        result = cli(
            "update",
            "--type",
            "score:phase",
            "--id",
            record["id"],
            "--transition",
            state,
            "--expected-revision",
            record["revision"],
        )
        assert result.returncode == 0, result.stdout + result.stderr
        record = json.loads(result.stdout)["record"]


def _row(text: str, subject: str) -> str:
    return next(line for line in text.splitlines() if f"**{subject}**" in line)


def test_roadmap_groups_idea_under_effort_placement(store, cli):
    _create_area(cli, "billing")
    _create_area(cli, "search")
    _create_effort(cli, "alpha")
    _place(cli, "alpha", "billing")
    _idea(cli, "refund-flow", status="open", area="search", effort="alpha")
    text = roadmap(store)
    assert "**refund-flow**" in _section(text, "billing")
    assert "**refund-flow**" not in _section(text, "search")


def test_roadmap_untriaged_when_effort_has_no_placement(store, cli):
    _create_area(cli, "search")
    _create_effort(cli, "alpha")
    _idea(cli, "orphaned", status="open", area="search", effort="alpha")
    text = roadmap(store)
    assert "**orphaned**" in _section(text, "untriaged")
    assert "**orphaned**" not in _section(text, "search")


def test_roadmap_moves_ideas_when_placement_changes(store, cli):
    _create_area(cli, "billing")
    _create_area(cli, "search")
    _create_effort(cli, "alpha")
    old = _place(cli, "alpha", "billing")
    idea = _idea(cli, "refund-flow", status="open", effort="alpha")
    before = roadmap(store)
    assert "**refund-flow**" in _section(before, "billing")
    result = cli(
        "supersede",
        "--type",
        "composer:placement",
        "--id",
        old["id"],
        "--expected-revision",
        old["revision"],
        "--payload",
        json.dumps({"area": "search"}),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    after = roadmap(store)
    assert "**refund-flow**" in _section(after, "search")
    assert "**refund-flow**" not in _section(after, "billing")
    shown = cli("get", "--type", "composer:idea", "--id", idea["id"])
    assert shown.returncode == 0, shown.stdout + shown.stderr
    assert json.loads(shown.stdout)["revision"] == idea["revision"]


def test_roadmap_shows_promotion_state(store, cli):
    _create_effort(cli, "alpha")
    _phase(cli, "phase-planned", "alpha")
    _phase(cli, "phase-running", "alpha", "in_progress")
    _phase(cli, "phase-gone", "alpha", "withdrawn")
    _idea(cli, "idea-planned", status="promoted", effort="alpha", phase="phase-planned")
    _idea(cli, "idea-running", status="promoted", effort="alpha", phase="phase-running")
    _idea(cli, "idea-gone", status="promoted", effort="alpha", phase="phase-gone")
    _idea(cli, "idea-bare", status="promoted", effort="alpha")
    text = roadmap(store)
    assert "in progress" in _row(text, "idea-planned")
    assert "in progress" in _row(text, "idea-running")
    assert "phase withdrawn" in _row(text, "idea-gone")
    bare = _row(text, "idea-bare")
    assert "promoted" in bare
    assert "in progress" not in bare
    assert "phase withdrawn" not in bare
