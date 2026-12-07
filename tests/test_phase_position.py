"""Handoff groups current records under an effort. Phase positions cannot be created."""

from __future__ import annotations

import json

import helpers as h

from orchestra.canon.project import open_store
from orchestra.views import render as views

EFFORT = "area"


def _phase(cli, defs, phase: str, ordinal: int) -> dict:
    return h.create_generic_record(
        cli,
        defs,
        "score:phase",
        subject=phase,
        extra_payload={"title": f"title of {phase}", "ordinal": ordinal, "effort": EFFORT},
    )


def _handoff(store) -> str:
    return views.render_view(views.VIEWS["handoff"], views.load_records(open_store(store)))


def _effort_section(handoff: str) -> str:
    start = handoff.index(f"## {EFFORT} (")
    end = handoff.find("\n## ", start + 1)
    return handoff[start:] if end == -1 else handoff[start:end]


def test_phase_positions_cannot_be_created(store, cli, resolved_contract):
    defs = h.record_defs_by_id(resolved_contract)
    h.create_generic_record(
        cli,
        defs,
        "score:effort",
        subject=EFFORT,
        extra_payload={"goal": "ship the area", "kind": "deliver"},
    )
    _phase(cli, defs, "area-one", 1)
    _phase(cli, defs, "area-two", 2)
    refused = cli(
        "create",
        "--type",
        "score:position",
        "--subject",
        "area-one",
        "--payload",
        json.dumps(
            {
                "position": "working on area-one",
                "scope": "phase",
                "effort": EFFORT,
                "phase": "area-one",
            }
        ),
    )
    assert refused.returncode != 0
    assert "retired" in refused.stdout + refused.stderr

    assert cli("validate").returncode == 0
    handoff = _handoff(store)
    section = _effort_section(handoff)
    assert "ship the area" in section
    assert "working on area-one" not in handoff
    assert "working on area-two" not in handoff
    assert "## area-one" not in handoff and "## area-two" not in handoff


def test_work_item_renders_under_its_effort_not_its_task_slug(store, cli, resolved_contract):
    defs = h.record_defs_by_id(resolved_contract)
    phase = h.create_generic_record(
        cli,
        defs,
        "score:phase",
        subject="area-one",
        extra_payload={"title": "first", "ordinal": 1, "effort": EFFORT},
    )
    task = h.create_generic_record(
        cli,
        defs,
        "score:work-item",
        subject="some-task",
        extra_payload={
            "title": "a task",
            "phase": phase["subject"],
            "effort": EFFORT,
            "kind": "deliver",
        },
    )
    h.transition(cli, "score:work-item", task, "in_progress")

    handoff = _handoff(store)
    assert "**some-task**" in _effort_section(handoff)
    assert "## some-task" not in handoff
