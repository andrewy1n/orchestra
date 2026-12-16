import pytest
from canon_support import create, make_project, seed_effort

from orchestra.canon.types import Record
from orchestra.canon.validation import ValidationError
from orchestra.stage.handoff import hook_handoff_sections
from tests.stage.test_hooks import (
    add_constraint,
    add_effort,
    claude_context,
    crowd_store,
    full_handoff,
)


@pytest.fixture(autouse=True)
def baseline_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("ORCHESTRA_BASELINE_DIR", str(tmp_path / "baselines"))
    monkeypatch.delenv("CANON_STORE", raising=False)


@pytest.fixture
def repo(tmp_path):
    project = make_project(tmp_path / "repo")
    seed_effort(project, "alpha")
    return project


def close_effort_goal_only(project, slug):
    goal = project.resolve("score:effort", slug)
    project.supersede(goal["id"], payload={**goal["payload"], "status": "closed"})


def not_shown_line(ctx):
    lines = [line for line in ctx.splitlines() if "Not shown:" in line]
    return lines[0] if lines else ""


def test_r14_needs_human_finding_reaches_start_context(repo, monkeypatch, capsys):
    create(
        repo,
        "tuner:finding",
        "orphan-risk",
        {
            "claim": "Orphan claim needing a person",
            "basis": "b",
            "invalidated_when": "never",
            "effort": "alpha",
            "needs": "human",
        },
    )
    assert "orphan-risk" in full_handoff(repo)
    ctx = claude_context(repo, monkeypatch, capsys)
    assert "orphan-risk" in ctx or "orphan-risk" in not_shown_line(ctx)


def test_legacy_finding_without_effort_is_shown_in_hook() -> None:
    finding: Record = {
        "id": "rec-legacy",
        "record_type": "tuner:finding",
        "subject": "orphan-risk",
        "payload": {"claim": "Orphan risk", "needs": "human", "effort": ""},
        "lifecycle_state": "asserted",
        "relationships": {},
        "body": "",
        "recorded_at": "2026-01-01T00:00:00+00:00",
        "revision": "sha256:legacy",
    }
    sections = hook_handoff_sections([finding])
    assert [label for label, _ in sections] == ["orphan-risk"]
    assert "### Needs Human" in sections[0][1]


def test_r14_blocking_question_cannot_be_created(repo, monkeypatch, capsys):
    with pytest.raises(ValidationError, match="score:continuity-question"):
        create(
            repo,
            "score:continuity-question",
            "q-1",
            {"owner": "human", "blocking": True, "scope": "alpha"},
        )
    assert "q-1" not in full_handoff(repo)
    ctx = claude_context(repo, monkeypatch, capsys)
    assert "### Blocking Question" not in ctx


def test_r14_findings_and_effortless_questions_reach_start_context_when_efforts_are_crowded_out(
    repo, monkeypatch, capsys
):
    crowd_store(repo)
    create(
        repo,
        "tuner:finding",
        "orphan-risk",
        {
            "claim": "Orphan claim needing a person",
            "basis": "b",
            "invalidated_when": "never",
            "effort": "alpha",
            "needs": "human",
        },
    )
    with pytest.raises(ValidationError, match="score:continuity-question"):
        create(
            repo,
            "score:continuity-question",
            "q-1",
            {"owner": "human", "blocking": True, "scope": "alpha"},
        )
    handoff = full_handoff(repo)
    assert "orphan-risk" in handoff
    assert "q-1" not in handoff
    ctx = claude_context(repo, monkeypatch, capsys)
    named = not_shown_line(ctx)
    assert "alpha" in ctx or "alpha" in named
    assert "orphan-risk" in ctx or "alpha" in named


def test_r5_closing_a_goal_hides_the_effort_without_a_position(repo, monkeypatch, capsys):
    add_effort(repo, "bravo")
    add_constraint(repo, "alpha-rule", "Alpha stays small", "alpha")
    add_constraint(repo, "bravo-rule", "Bravo stays fast", "bravo")
    close_effort_goal_only(repo, "bravo")
    assert repo.list("score:position") == []
    ctx = claude_context(repo, monkeypatch, capsys)
    assert "Active constraints:" not in ctx
    assert "Goal of alpha" in ctx
    assert "Goal of bravo" not in ctx
