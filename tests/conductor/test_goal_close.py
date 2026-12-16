"""Closing an effort supersedes its goal with status closed; views drop it."""

from __future__ import annotations

import json

import helpers as h

from orchestra.canon.project import open_store
from orchestra.views import render as views


def _effort(cli, defs, effort: str) -> dict:
    return h.create_generic_record(
        cli,
        defs,
        "score:effort",
        subject=effort,
        extra_payload={"goal": f"goal of {effort}", "kind": "deliver"},
    )


def _close(cli, record_type: str, record: dict) -> None:
    payload = {**record["payload"], "status": "closed"}
    result = cli(
        "supersede",
        "--type",
        record_type,
        "--id",
        record["id"],
        "--expected-revision",
        record["revision"],
        "--payload",
        json.dumps(payload),
    )
    assert result.returncode == 0, result.stdout + result.stderr


def _render(cli, *args: str) -> str:
    result = cli(*args)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def _handoff(store) -> str:
    return views.render_view(views.VIEWS["handoff"], views.load_records(open_store(store)))


def test_closed_effort_stays_listed_as_closed(store, cli, resolved_contract):
    defs = h.record_defs_by_id(resolved_contract)
    _effort(cli, defs, "open-effort")
    goal = _effort(cli, defs, "done-effort")
    _close(cli, "score:effort", goal)
    refused = cli(
        "create",
        "--type",
        "score:position",
        "--subject",
        "done-effort",
        "--payload",
        json.dumps({"position": "closed note", "scope": "effort", "effort": "done-effort"}),
    )
    assert refused.returncode != 0
    assert "retired" in refused.stdout + refused.stderr

    handoff = _handoff(store)
    assert "## done-effort (closed)" in handoff
    assert "goal of done-effort" not in handoff
    assert "goal of open-effort" in handoff
    assert "### Position" not in handoff
    assert _render(cli, "validate")


def test_reopened_effort_returns_to_the_handoff(store, cli, resolved_contract):
    defs = h.record_defs_by_id(resolved_contract)
    goal = _effort(cli, defs, "back-effort")
    _close(cli, "score:effort", goal)
    closed = json.loads(
        _render(
            cli,
            "list",
            "--type",
            "score:effort",
            "--subject",
            "back-effort",
            "--state",
            "active",
            "--full",
        )
    )["records"][0]
    result = cli(
        "supersede",
        "--type",
        "score:effort",
        "--id",
        closed["id"],
        "--expected-revision",
        closed["revision"],
        "--payload",
        json.dumps({"status": "open"}),
    )
    assert result.returncode == 0, result.stdout + result.stderr

    assert "back-effort" in _handoff(store)
    assert _render(cli, "validate")


def test_status_rejects_values_other_than_open_or_closed(store, cli, resolved_contract):
    defs = h.record_defs_by_id(resolved_contract)
    goal = _effort(cli, defs, "some-effort")
    payload = {**goal["payload"], "status": "finished"}
    result = cli(
        "supersede",
        "--type",
        "score:effort",
        "--id",
        goal["id"],
        "--expected-revision",
        goal["revision"],
        "--payload",
        json.dumps(payload),
    )
    assert result.returncode != 0
