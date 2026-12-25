from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

import pytest
from canon_support import create, make_project
from fastapi.testclient import TestClient

from dashboard.backend.server import schemas
from dashboard.backend.server.app import create_app
from dashboard.backend.shipped import ListingState, shipped_view
from orchestra.canon.project import Project
from orchestra.tools.github import GitHubPullRequest
from orchestra.views.read.phase import PhaseEvidence, PhaseRow, RequirementRow
from orchestra.views.read.snapshot import EffortView

EFFORT = "alpha"
PHASE = "p1"
PHASE_BODY = (
    "## Problem\n\nP\n\n## Approach\n\nA\n\n## Exit criteria\n\nE\n\n"
    "## Requirements\n\nR1: First behavior.\nR2: Second behavior.\n\n## Landing\n"
)
MERGED_AT = datetime(2026, 1, 2, 3, 4, tzinfo=timezone.utc)


@pytest.fixture
def project(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "repo")
    create(project, "score:effort", EFFORT, {"goal": "Ship", "kind": "deliver"})
    record = create(
        project,
        "score:phase",
        PHASE,
        {"title": "Phase one", "ordinal": 1, "effort": EFFORT, "weight": "light"},
        PHASE_BODY,
    )
    project.update(record["id"], transition="in_progress")
    return project


def _merged(
    number: int,
    title: str = "feat: add filters",
    *,
    branch: str = "feat/filters",
    hours: int = 0,
    state: Literal["OPEN", "CLOSED", "MERGED"] = "MERGED",
) -> GitHubPullRequest:
    return GitHubPullRequest(
        number,
        f"https://github.com/o/r/pull/{number}",
        state,
        False,
        MERGED_AT + timedelta(hours=hours) if state == "MERGED" else None,
        branch,
        "abc",
        title,
        120,
        14,
    )


def _shipped(
    project: Project, *listed: GitHubPullRequest, state: ListingState = "available"
) -> schemas.ShippedResponse:
    app = create_app(project, lambda: listed, pull_request_state=lambda: state)
    response = TestClient(app).get("/api/shipped")
    assert response.status_code == 200, response.text
    return schemas.ShippedResponse.model_validate(response.json())


def test_merged_pull_requests_come_newest_first_without_the_unmerged_ones(
    project: Project,
) -> None:
    body = _shipped(
        project,
        _merged(4),
        _merged(7, state="OPEN"),
        _merged(6, state="CLOSED"),
        _merged(5, hours=2),
    )

    assert [change.number for change in body.changes] == [5, 4]
    newest = body.changes[0]
    assert newest.url == "https://github.com/o/r/pull/5"
    assert newest.merged_at == MERGED_AT + timedelta(hours=2)
    assert (newest.additions, newest.deletions, newest.phase) == (120, 14, None)


@pytest.mark.parametrize(
    ("title", "kind", "scope", "text"),
    [
        ("feat(dashboard): add filters", "feature", "dashboard", "add filters"),
        ("fix: stop the leak", "fix", "", "stop the leak"),
        ("perf(canon)!: read once", "fix", "canon", "read once"),
        ("refactor(views): split", "internal", "views", "split"),
        ("release: 1.2", "other", "", "release: 1.2"),
        ("Add filters", "other", "", "Add filters"),
    ],
)
def test_the_title_gives_the_kind_the_scope_and_the_text(
    project: Project, title: str, kind: str, scope: str, text: str
) -> None:
    [change] = _shipped(project, _merged(4, title)).changes

    assert (change.kind, change.scope, change.title) == (kind, scope, text)


def test_a_phase_branch_names_the_phase_that_it_landed(project: Project) -> None:
    [change] = _shipped(project, _merged(4, branch=f"phase/{PHASE}")).changes

    assert change.kind == "phase"
    assert change.phase is not None
    assert (change.phase.subject, change.phase.title, change.phase.effort) == (
        PHASE,
        "Phase one",
        EFFORT,
    )
    assert (change.phase.requirements_proven, change.phase.requirements_total) == (0, 2)


def test_a_recorded_landing_names_the_phase_of_another_branch(project: Project) -> None:
    create(
        project,
        "conductor:landing",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "number": 4,
            "url": "https://github.com/o/r/pull/4",
            "head_sha": "abc",
            "result": "success",
        },
    )

    landed, other = _shipped(project, _merged(4, hours=1), _merged(3)).changes

    assert landed.phase is not None
    assert landed.phase.subject == PHASE
    assert other.phase is None


def test_a_phase_branch_without_a_record_keeps_the_kind_of_its_title(project: Project) -> None:
    [change] = _shipped(project, _merged(4, branch="phase/unknown")).changes

    assert (change.kind, change.phase) == ("feature", None)


def test_only_verified_requirements_count_as_proven() -> None:
    evidence = PhaseEvidence(
        phase=PHASE,
        weight="light",
        requirements=(
            RequirementRow(PHASE, "R1", "first", "verified", "", None, 1),
            RequirementRow(PHASE, "R2", "second", "unverified", "", None, 1),
        ),
        stage="closed",
        integration=None,
        release_ready=True,
        decisions=(),
        non_goals="",
    )
    row = PhaseRow(
        subject=PHASE,
        title="Phase one",
        ordinal=1,
        state="done",
        done=3,
        total=4,
        evidence=evidence,
    )
    effort = EffortView(effort=EFFORT, goal="", status="live", phases=[row])

    [change] = shipped_view([effort], (_merged(4, branch=f"phase/{PHASE}"),), "available").changes

    assert change.phase is not None
    assert (change.phase.requirements_proven, change.phase.requirements_total) == (1, 2)
    assert change.phase.tasks_done == 3


@pytest.mark.parametrize("state", ["loading", "unavailable", "available"])
def test_an_empty_answer_says_what_is_known_about_github(
    project: Project, state: ListingState
) -> None:
    body = _shipped(project, state=state)

    assert (body.state, body.changes) == (state, [])


def test_a_dashboard_without_a_pull_request_reader_reports_it_as_off(project: Project) -> None:
    body = TestClient(create_app(project)).get("/api/shipped").json()

    assert body == {"state": "off", "changes": []}
