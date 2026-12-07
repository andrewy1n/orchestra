from pathlib import Path

import pytest
from conftest import git
from fastapi.testclient import TestClient
from test_review_stage import EFFORT, _project_with_phases

from dashboard.backend.server.app import create_app
from orchestra.canon.project import open_store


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
    assert "Confirm the tax rule." in card["progress"]["blockers"]["items"]
    assert "Confirm the tax rule." in {row["title"] for row in hub.json()["needs_you"]}
    assert card["area"] == "billing"
    assert card["effort_kind"] == "repair"


def test_real_hub_lists_unsigned_manual_check_until_signed(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ORCHESTRA_SIGNED_BY", "maintainer")
    project = open_store(store)
    project.create(
        record_type="score:effort",
        subject="alpha",
        payload={"goal": "Ship alpha.", "kind": "deliver"},
    )
    check = project.create(
        record_type="tuner:check-run",
        subject="alpha-check",
        payload={
            "phase": "p",
            "criterion_id": "manual-check",
            "effort": "alpha",
            "method": "manual",
            "result": "pass",
            "revision": "abc",
            "signed_by": "",
        },
        body="Ready for sign-off.",
    )
    with TestClient(create_app(project)) as client:
        hub = client.get("/api/hub")
        assert hub.is_success, hub.text
        [need] = hub.json()["needs_you"]
        assert need["subject"] == check["id"]
        assert need["href"] == f"#/needs/alpha/{check['id']}"
        detail = client.get("/api/needs", params={"effort": "alpha", "id": check["id"]})
        assert detail.is_success, detail.text
        assert detail.json()["item"]["kind"] == "unsigned-check"
        signed = client.post(
            "/api/needs",
            json={"id": check["id"], "action": "sign", "revision": check["revision"]},
        )
        assert signed.is_success, signed.text
        hub = client.get("/api/hub")
        assert hub.is_success, hub.text
        assert hub.json()["needs_you"] == []


def test_real_hub_lists_continuity_and_finding_actions_until_resolved(
    store: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ORCHESTRA_SIGNED_BY", "maintainer")
    project = open_store(store)
    project.create(
        record_type="score:effort",
        subject="alpha",
        payload={"goal": "Ship alpha.", "kind": "deliver"},
    )
    finding = project.create(
        record_type="tuner:finding",
        subject="human-finding",
        payload={
            "claim": "Choose whether to accept the finding.",
            "basis": "observed",
            "needs": "human",
            "effort": "alpha",
            "invalidated_when": "decision recorded",
        },
        body=(
            "## Evidence\n\nThe review reported a finding."
            "\n\n## Consequence\n\nThe decision remains pending."
            "\n\n## Follow-up\n\nReview the finding."
        ),
    )
    expected = {finding["id"]: ("needs-human", "accept")}
    with TestClient(create_app(project)) as client:
        hub = client.get("/api/hub")
        assert hub.is_success, hub.text
        assert {item["subject"] for item in hub.json()["needs_you"]} == set(expected)
        for item in hub.json()["needs_you"]:
            item_id = item["subject"]
            kind, action = expected[item_id]
            assert item["href"] == f"#/needs/alpha/{item_id}"
            detail = client.get("/api/needs", params={"effort": "alpha", "id": item_id})
            assert detail.is_success, detail.text
            gate = detail.json()["item"]
            assert gate["kind"] == kind
            assert action in {choice["action"] for choice in gate["approval"]["confirm_choices"]}
            resolution = client.post(
                "/api/needs",
                json={
                    "id": item_id,
                    "action": action,
                    "revision": gate["revision"],
                    "note": "Recorded the review decision.",
                },
            )
            assert resolution.is_success, resolution.text
        hub = client.get("/api/hub")
        assert hub.is_success, hub.text
        assert hub.json()["needs_you"] == []


def test_git_merge_clears_the_completed_phase_blocker_without_a_store_write(tmp_path: Path) -> None:
    project, _ = _project_with_phases(tmp_path, "previous", "current")
    record = next(row for row in project.list("score:phase") if row["subject"] == "previous")
    project.update(record["id"], transition="done")
    branch = "phase/previous"
    params = {"effort": EFFORT, "phase": "previous"}

    with TestClient(create_app(project)) as client:
        hub = client.get("/api/hub")
        detail = client.get("/api/phase", params=params)
        assert hub.is_success, hub.text
        assert detail.is_success, detail.text
        assert branch in {need["title"] for need in hub.json()["needs_you"]}
        assert branch in detail.json()["progress"]["blockers"]["items"]
        assert branch not in hub.json()["active_phases"][0]["progress"]["blockers"]["items"]

        token = project.change_token()
        merged = git(project.project_root, "merge", "--ff-only", branch)
        assert merged.returncode == 0, merged.stderr
        assert project.change_token() == token
        hub = client.get("/api/hub")
        detail = client.get("/api/phase", params=params)
        assert hub.is_success, hub.text
        assert detail.is_success, detail.text
        assert branch not in {need["title"] for need in hub.json()["needs_you"]}
        assert branch not in detail.json()["progress"]["blockers"]["items"]
