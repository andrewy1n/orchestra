"""Trace fields stay optional and acceptances stay retired."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import helpers as h


def _record(name: str) -> dict:
    return h.record_def(name)


def test_trace_fields_are_optional_in_the_contract():
    work_item = _record("work-item")
    acceptance = _record("acceptance")
    assert {"requirements", "decisions"} <= set(work_item["optional_payload"])
    assert "requirement" in acceptance["optional_payload"]
    work_required = set(work_item["payload"]) - set(work_item["optional_payload"])
    acceptance_required = set(acceptance["payload"]) - set(acceptance["optional_payload"])
    assert "requirements" not in work_required
    assert "decisions" not in work_required
    assert "requirement" not in acceptance_required


def test_criterion_optional_in_contract():
    acceptance = _record("acceptance")
    assert "criterion" in acceptance["payload"]
    assert "criterion" in acceptance["optional_payload"]
    required = set(acceptance["payload"]) - set(acceptance["optional_payload"])
    assert "criterion" not in required


def test_thin_deliver_cli_capture_refuses_acceptance(store, cli, resolved_contract):
    """A work-item still applies. score:acceptance is retired."""
    assert store.is_dir()
    defs = h.record_defs_by_id(resolved_contract)
    phase = "thin-deliver-phase"
    effort = "thin-deliver-effort"
    h.create_generic_record(
        cli,
        defs,
        "score:phase",
        subject=phase,
        extra_payload={"title": "Thin deliver phase", "ordinal": 1, "effort": effort},
    )
    refused = cli(
        "create",
        "--type",
        "score:acceptance",
        "--subject",
        "thin-deliver-create",
        "--payload",
        json.dumps(
            {
                "method": "tdd",
                "phase": phase,
                "effort": effort,
                "verify_command": "true",
                "requirement": "R1",
            }
        ),
    )
    assert refused.returncode != 0
    assert "retired" in refused.stdout + refused.stderr

    batch = Path(tempfile.mkdtemp(prefix="plan-trace-")) / "batch.ndjson"
    batch.write_text(
        json.dumps(
            {
                "op": "create",
                "type": "score:work-item",
                "subject": "thin-deliver-capture",
                "payload": {
                    "title": "Thin capture task",
                    "phase": phase,
                    "kind": "deliver",
                    "assignee": "",
                    "effort": effort,
                    "executor": "inline",
                    "size": "S",
                    "estimate_minutes": 5,
                    "requirements": ["R1"],
                },
                "body": "## Description\n\nR1: the work item applies without an acceptance.\n",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    captured = cli("apply", str(batch))
    assert captured.returncode == 0, captured.stdout + captured.stderr
    listed = cli("list", "--type", "score:work-item", "--subject", "thin-deliver-capture", "--full")
    assert listed.returncode == 0, listed.stdout + listed.stderr
    items = json.loads(listed.stdout)["records"]
    assert len(items) == 1
    assert items[0]["payload"]["requirements"] == ["R1"]
    acceptances = cli("list", "--type", "score:acceptance", "--state", "active")
    assert acceptances.returncode == 0, acceptances.stdout + acceptances.stderr
    assert json.loads(acceptances.stdout)["count"] == 0
