"""Oracle tests for composer:idea in the dashboard backlog panel and its dismissal."""

from __future__ import annotations

import json
import sys

import helpers as h
import pytest
from conftest import REPO_ROOT
from fastapi.testclient import TestClient

sys.path.insert(0, str(REPO_ROOT))
from test_dashboard_model import _effort, _goal, _target

from dashboard.backend.server.app import create_app
from orchestra.canon.project import open_store
from orchestra.views.read import snapshot as snapshot_mod


@pytest.fixture()
def defs(resolved_contract):
    return h.record_defs_by_id(resolved_contract)


def _idea(
    cli,
    defs,
    subject: str,
    effort: str,
    *,
    status: str = "open",
    source: str = "",
    phase: str = "",
    body: str = "",
) -> dict:
    payload = {"effort": effort, "status": status, "kind": "deliver"}
    if source:
        payload["source"] = source
    if phase:
        payload["phase"] = phase
    args = [
        "create",
        "--type",
        "composer:idea",
        "--subject",
        subject,
        "--payload",
        json.dumps(payload),
    ]
    if body:
        args.extend(["--body", body])
    result = cli(*args)
    assert result.returncode == 0, result.stdout + result.stderr
    return json.loads(result.stdout)["record"]


def test_r9_dashboard_backlog_panel_lists_open_ideas_grouped_by_effort(store, cli, defs):
    _goal(cli, defs, "alpha")
    _goal(cli, defs, "beta")
    open_a = _idea(cli, defs, "park-a", "alpha", body="## Note\n\ndo alpha later")
    _idea(cli, defs, "park-b", "beta", body="## Note\n\ndo beta later")
    promoted = _idea(cli, defs, "park-promoted", "alpha")
    cli(
        "supersede",
        "--type",
        "composer:idea",
        "--id",
        promoted["id"],
        "--expected-revision",
        "@current",
        "--payload",
        json.dumps({"effort": "alpha", "status": "promoted"}),
    )
    dismissed = _idea(cli, defs, "park-dismissed", "alpha")
    cli(
        "supersede",
        "--type",
        "composer:idea",
        "--id",
        dismissed["id"],
        "--expected-revision",
        "@current",
        "--payload",
        json.dumps({"effort": "alpha", "status": "dismissed", "dismissed_reason": "unrecorded"}),
    )

    snapshot = snapshot_mod.load_snapshot(_target(store))
    alpha = _effort(snapshot, "alpha")
    beta = _effort(snapshot, "beta")
    assert [item.subject for item in alpha.backlog] == ["park-a"]
    assert alpha.backlog[0].id == open_a["id"]
    assert alpha.backlog[0].text == "do alpha later"
    assert alpha.backlog[0].record_type == "composer:idea"
    assert [item.subject for item in beta.backlog] == ["park-b"]
    assert all(item.status == "open" for item in alpha.backlog + beta.backlog)


def _stored_idea(cli, subject: str) -> dict:
    result = cli("list", "--type", "composer:idea", "--full")
    assert result.returncode == 0, result.stdout + result.stderr
    records = [r for r in json.loads(result.stdout)["records"] if r["subject"] == subject]
    superseded = {i for r in records for i in r["relationships"].get("supersedes", [])}
    (current,) = [r for r in records if r["id"] not in superseded]
    return current["payload"]


def _dismiss(store, idea_id: str, **fields: str) -> int:
    client = TestClient(
        create_app(open_store(store)),
        base_url="http://localhost",
        client=("127.0.0.1", 12345),
        raise_server_exceptions=False,
    )
    response = client.post(
        f"/api/ideas/{idea_id}/dismiss", json=fields, headers={"origin": "http://localhost"}
    )
    return response.status_code


def test_R18_dismiss_writes_reason(store, cli, defs):
    _goal(cli, defs, "alpha")
    idea = _idea(cli, defs, "park-me", "alpha")
    other = _idea(cli, defs, "keep-me", "alpha")
    assert _dismiss(store, idea["id"], reason="obsolete") == 200
    payload = _stored_idea(cli, "park-me")
    assert payload["status"] == "dismissed"
    assert payload["dismissed_reason"] == "obsolete"
    assert "replaced_by" not in payload
    assert _dismiss(store, other["id"], reason="duplicate", replaced_by="park-me") == 200
    payload = _stored_idea(cli, "keep-me")
    assert payload["status"] == "dismissed"
    assert payload["dismissed_reason"] == "duplicate"
    assert payload["replaced_by"] == "park-me"


@pytest.mark.parametrize("fields", [{"reason": "unrecorded"}, {}])
def test_R18_dismiss_refuses_unrecorded(store, cli, defs, fields):
    _goal(cli, defs, "alpha")
    idea = _idea(cli, defs, "park-me", "alpha")
    assert _dismiss(store, idea["id"], **fields) == 400
    assert _stored_idea(cli, "park-me")["status"] == "open"


def test_R18_dismiss_refuses_unknown_reason(store, cli, defs):
    _goal(cli, defs, "alpha")
    idea = _idea(cli, defs, "park-me", "alpha")
    assert _dismiss(store, idea["id"], reason="because") == 400
    assert _stored_idea(cli, "park-me")["status"] == "open"


@pytest.mark.parametrize("reason", ["duplicate", "superseded"])
def test_R18_duplicate_needs_replaced_by(store, cli, defs, reason):
    _goal(cli, defs, "alpha")
    idea = _idea(cli, defs, "park-me", "alpha")
    assert _dismiss(store, idea["id"], reason=reason) == 400
    assert _stored_idea(cli, "park-me")["status"] == "open"
    assert _dismiss(store, idea["id"], reason=reason, replaced_by="") == 400
    assert _stored_idea(cli, "park-me")["status"] == "open"


@pytest.mark.parametrize("reason", ["wont-do", "done-elsewhere", "obsolete"])
def test_R18_other_reasons_need_no_replaced_by(store, cli, defs, reason):
    _goal(cli, defs, "alpha")
    idea = _idea(cli, defs, "park-me", "alpha")
    assert _dismiss(store, idea["id"], reason=reason) == 200
    payload = _stored_idea(cli, "park-me")
    assert payload["status"] == "dismissed"
    assert payload["dismissed_reason"] == reason


@pytest.mark.parametrize("reason", ["wont-do", "done-elsewhere", "obsolete"])
def test_R18_replaced_by_refused_without_a_replacement_reason(store, cli, defs, reason):
    _goal(cli, defs, "alpha")
    idea = _idea(cli, defs, "park-me", "alpha")
    assert _dismiss(store, idea["id"], reason=reason, replaced_by="keep-me") == 400
    assert _stored_idea(cli, "park-me")["status"] == "open"
