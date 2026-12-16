from __future__ import annotations

from tests.stage.test_roadmap_idea_state import _idea, _phase, _row
from tests.stage.test_roadmap_view import _create_area, _create_effort, run_orchestra


def _delivered_fixture(cli) -> None:
    _create_area(cli, "billing")
    _create_effort(cli, "alpha")
    _phase(cli, "phase-done", "alpha", "in_progress", "done")
    _phase(cli, "phase-running", "alpha", "in_progress")
    _idea(cli, "idea-delivered", status="promoted", effort="alpha", phase="phase-done")
    _idea(cli, "idea-running", status="promoted", effort="alpha", phase="phase-running")
    _idea(cli, "idea-open", status="open", area="billing")


def _dismissed_fixture(cli) -> None:
    _create_area(cli, "billing")
    _idea(cli, "idea-open", status="open", area="billing")
    _idea(cli, "idea-other", status="open", area="billing")
    _idea(
        cli,
        "idea-dup",
        status="dismissed",
        area="billing",
        dismissed_reason="duplicate",
        replaced_by="idea-other",
    )
    _idea(
        cli,
        "idea-nope",
        status="dismissed",
        area="billing",
        dismissed_reason="wont-do",
    )


def _view(store, *flags: str) -> str:
    result = run_orchestra(store, "view", "roadmap", *flags)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_roadmap_hides_delivered_by_default(store, cli):
    _delivered_fixture(cli)
    text = _view(store)
    assert "**idea-delivered**" not in text
    assert "**idea-running**" in text
    assert "**idea-open**" in text


def test_roadmap_delivered_flag_shows_them(store, cli):
    _delivered_fixture(cli)
    text = _view(store, "--delivered")
    assert "delivered" in _row(text, "idea-delivered")
    assert "**idea-running**" in text
    assert "**idea-open**" in text


def test_roadmap_hides_dismissed_by_default(store, cli):
    _dismissed_fixture(cli)
    text = _view(store)
    assert "**idea-dup**" not in text
    assert "**idea-nope**" not in text
    assert "**idea-open**" in text
    flagged = _view(store, "--dismissed")
    assert "**idea-dup**" in flagged


def test_roadmap_dismissed_flag_shows_reason(store, cli):
    _dismissed_fixture(cli)
    text = _view(store, "--dismissed")
    dup = _row(text, "idea-dup")
    assert "duplicate" in dup
    assert "idea-other" in dup
    nope = _row(text, "idea-nope")
    assert "wont-do" in nope
    assert "idea-other" not in nope
    assert "**idea-open**" in text
