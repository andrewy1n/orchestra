from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_review_stage import EFFORT, _project_with_phases

from dashboard.backend.progress import build_progress
from dashboard.backend.server.app import create_app
from dashboard.backend.server.schemas import NeedsYouItem
from orchestra.canon.project import Project, open_store
from orchestra.conductor.phases.progress.attention import needs_you_items
from orchestra.tools.github import GitHubPullRequest
from orchestra.views.read.phase import PhaseRow
from orchestra.views.read.pull_requests import PullRequestListing


def test_r9_hub_and_phase_return_the_same_progress(store: Path) -> None:
    project = open_store(store)
    project.create(
        record_type="composer:area",
        subject="billing",
        payload={"title": "Billing"},
        body="## Scope\n\nBilling work.",
    )
    project.create(
        record_type="score:effort",
        subject="invoices",
        payload={"goal": "Ship invoices.", "kind": "repair"},
    )
    project.create(
        record_type="composer:placement",
        subject="invoices",
        payload={"area": "billing"},
    )
    phase = project.create(
        record_type="score:phase",
        subject="issue-invoices",
        payload={"effort": "invoices", "title": "Issue invoices", "ordinal": 1, "weight": "light"},
        body="## Problem\n\nIssue invoices.\n\n## Approach\n\nFix issuance.\n\n## Exit criteria\n\nInvoices issue.\n\n## Requirements\n\nR1: Issue an invoice.",
    )
    project.update(phase["id"], transition="in_progress")
    project.create(
        record_type="score:work-item",
        subject="fix-issue",
        payload={
            "effort": "invoices",
            "phase": "issue-invoices",
            "kind": "repair",
            "title": "Fix issuance",
            "assignee": "",
        },
        body="## Description\n\nCorrect issuance.",
    )
    project.create(
        record_type="tuner:finding",
        subject="tax-rule",
        payload={
            "claim": "Confirm the tax rule.",
            "basis": "observed",
            "needs": "human",
            "effort": "invoices",
            "invalidated_when": "a person decides",
        },
        body=(
            "## Evidence\n\nThe tax rule is unset.\n\n## Consequence\n\nInvoices wait."
            "\n\n## Follow-up\n\nConfirm the tax rule."
        ),
    )
    with TestClient(create_app(project)) as client:
        hub = client.get("/api/hub")
        detail = client.get("/api/phase", params={"effort": "invoices", "phase": "issue-invoices"})
    assert hub.status_code == 200, hub.text
    assert detail.status_code == 200, detail.text
    [card] = hub.json()["active_phases"]
    assert "progress" in detail.json()
    assert detail.json()["progress"] == card["progress"]
    assert card["progress"]["tasks"]["total"] == 1
    assert "human gate: tax-rule" in card["progress"]["blockers"]["items"]
    assert hub.json()["needs_you"] == []
    assert card["area"] == "billing"
    assert card["effort_kind"] == "repair"


def _landed_phase(project: Project, result: str) -> None:
    project.create(
        record_type="conductor:landing",
        subject="current",
        payload={
            "phase": "current",
            "effort": EFFORT,
            "number": 7,
            "url": "https://github.com/o/r/pull/7",
            "head_sha": "abc",
            "result": result,
        },
    )


def _listed(is_draft: bool) -> PullRequestListing:
    return (
        GitHubPullRequest(
            7, "https://github.com/o/r/pull/7", "OPEN", is_draft, None, "phase/current", "abc"
        ),
    )


def _needs_and_blockers(client: TestClient) -> tuple[list[NeedsYouItem], list[str]]:
    hub = client.get("/api/hub")
    detail = client.get("/api/phase", params={"effort": EFFORT, "phase": "current"})
    assert hub.is_success, hub.text
    assert detail.is_success, detail.text
    [card] = hub.json()["active_phases"]
    blockers = detail.json()["progress"]["blockers"]["items"]
    assert card["progress"]["blockers"]["items"] == blockers
    return [NeedsYouItem.model_validate(item) for item in hub.json()["needs_you"]], blockers


@pytest.mark.parametrize("pull_requests", [(), _listed(is_draft=True)], ids=["no-gh", "listed"])
def test_a_draft_pull_request_names_the_missing_gate_terms(
    tmp_path: Path, pull_requests: PullRequestListing
) -> None:
    project, _ = _project_with_phases(tmp_path, "current")
    _landed_phase(project, "blocked")

    with TestClient(create_app(project, lambda: pull_requests)) as client:
        [need], blockers = _needs_and_blockers(client)

    assert (need.kind, need.phase) == ("draft-pr-blockers", "current")
    assert need.href == f"#/phase/{EFFORT}/current"
    assert need.details
    assert all(detail.startswith("missing ") for detail in need.details)
    assert need.details == blockers


@pytest.mark.parametrize(
    ("gate_missing", "expected"),
    [
        (None, ("The missing gate terms are not available.",)),
        ((), ()),
    ],
    ids=["unavailable", "passed"],
)
def test_draft_reports_unavailable_checks_without_blocking_on_passed_checks(
    tmp_path: Path, gate_missing: tuple[str, ...] | None, expected: tuple[str, ...]
) -> None:
    project, _ = _project_with_phases(tmp_path, "current")
    _landed_phase(project, "blocked")
    records = project.list("score:phase") + project.list("conductor:landing")
    needs = needs_you_items(
        records,
        EFFORT,
        pull_requests={},
        gate_missing={} if gate_missing is None else {"current": gate_missing},
        branch_merged=(),
    )
    [need] = needs
    assert need.kind == "draft-pr-blockers"
    assert need.details == expected
    assert need.text == (expected[0] if expected else "No gate term is missing.")

    phase = PhaseRow(
        subject="current", title="Current", ordinal=1, state="in_progress", done=0, total=0
    )
    assert build_progress(phase, (), needs).blockers.items == expected


def test_a_pull_request_that_awaits_merge_is_not_a_phase_blocker(tmp_path: Path) -> None:
    project, _ = _project_with_phases(tmp_path, "current")
    _landed_phase(project, "success")

    with TestClient(create_app(project, lambda: _listed(is_draft=False))) as client:
        [need], blockers = _needs_and_blockers(client)

    assert need.kind == "pr-awaiting-merge"
    assert not {need.title, need.text} & set(blockers)


def test_a_finished_effort_keeps_its_unmet_milestone_on_the_hub(store: Path) -> None:
    project = open_store(store)
    project.create(
        record_type="score:effort",
        subject="alpha",
        payload={"goal": "Ship alpha.", "kind": "deliver"},
    )
    project.create(
        record_type="score:milestone",
        subject="cutover",
        payload={"title": "Cutover", "ordinal": 1, "effort": "alpha"},
        body="## Outcome\n\nCut over.\n\n## Exit criteria\n\n- It is fast.\n",
    )
    phase = project.create(
        record_type="score:phase",
        subject="ship",
        payload={"title": "Ship", "ordinal": 1, "effort": "alpha", "milestone": "cutover"},
        body=(
            "## Problem\n\nT.\n\n## Approach\n\nT.\n\n## Exit criteria\n\nT.\n\n"
            "## Outcome\n\n### Landed\n\nShipped.\n"
        ),
    )
    for state in ("in_progress", "done"):
        project.update(phase["id"], transition=state)

    with TestClient(create_app(project)) as client:
        hub = client.get("/api/hub").json()
        [effort] = client.get("/api/snapshot").json()["efforts"]

    assert effort["finished"] is True
    assert hub["needs_you"] == effort["needs_you"]
    [need] = hub["needs_you"]
    assert (need["kind"], need["text"], need["href"]) == (
        "milestone-unmet",
        "It is fast.",
        "#/milestone/alpha/cutover",
    )
