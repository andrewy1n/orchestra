from pathlib import Path

import pytest
from fastapi.testclient import TestClient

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
        payload={"effort": "invoices", "title": "Issue invoices", "ordinal": 1},
        body="## Problem\n\nIssue invoices.\n\n## Approach\n\nFix issuance.\n\n## Exit criteria\n\nInvoices issue.",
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
    with TestClient(create_app(project)) as client:
        hub = client.get("/api/hub")
        detail = client.get("/api/phase", params={"effort": "invoices", "phase": "issue-invoices"})
    assert hub.status_code == 200, hub.text
    assert detail.status_code == 200, detail.text
    [card] = hub.json()["active_phases"]
    assert "progress" in detail.json()
    assert detail.json()["progress"] == card["progress"]
    assert card["progress"]["tasks"]["total"] == 1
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
    acceptance = project.create(
        record_type="score:acceptance",
        subject="manual-check",
        payload={
            "method": "manual",
            "effort": "alpha",
            "criterion": "Review alpha.",
            "verify_command": "",
        },
        body="Review the release.",
    )
    check = project.create(
        record_type="tuner:check-run",
        subject="alpha-check",
        payload={
            "criterion_id": acceptance["id"],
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
