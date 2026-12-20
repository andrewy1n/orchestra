from __future__ import annotations

import json
from pathlib import Path

from canon_support import make_project

from orchestra.conductor.agents.telemetry import (
    DeliverEvent,
    EventKind,
    EventOwner,
    append_event,
    events_path,
)
from orchestra.tools import Git
from orchestra.views.read.stops import OwnerStops, owner_stops
from tests.interfaces.interfaces_support import invoke


def _event(
    at: str,
    kind: EventKind,
    *,
    owner: EventOwner | None = None,
    summary: str = "event",
) -> DeliverEvent:
    return DeliverEvent(
        at=at,
        group="build",
        scope="phase",
        kind=kind,
        summary=summary,
        owner=owner,
    )


def _write(repo: Path, phase: str, events: list[DeliverEvent]) -> None:
    for event in events:
        append_event(repo, phase, event)


def test_stops_view_sums_counts_and_hours_per_owner_across_phases(tmp_path: Path) -> None:
    project = make_project(tmp_path / "repo")
    root = project.project_root
    _write(
        root,
        "alpha",
        [
            _event("2026-12-20T10:00:00Z", "FAULT", owner="code"),
            _event("2026-12-20T11:00:00Z", "JOB"),
            _event("2026-12-20T11:30:00Z", "BLOCKED"),
            _event("2026-12-20T12:00:00Z", "WAVE"),
        ],
    )
    _write(
        root,
        "beta",
        [
            _event("2026-12-20T08:00:00Z", "REFUSED", owner="code"),
            _event("2026-12-20T08:30:00Z", "VERIFY"),
            _event("2026-12-20T09:00:00Z", "BLOCKED", owner="runner"),
        ],
    )

    result = invoke("orchestra", ["view", "stops"], root)

    assert result.code == 0, result.err
    assert result.err == ""
    assert "code 2 1.5" in result.out
    assert "unknown 1 0.5" in result.out
    assert "runner 1 0" in result.out


def test_stops_view_phase_limits_to_one_phase(tmp_path: Path) -> None:
    project = make_project(tmp_path / "repo")
    root = project.project_root
    _write(
        root,
        "alpha",
        [
            _event("2026-12-20T10:00:00Z", "FAULT", owner="code"),
            _event("2026-12-20T11:00:00Z", "JOB"),
        ],
    )
    _write(
        root,
        "beta",
        [
            _event("2026-12-20T08:00:00Z", "BLOCKED", owner="runner"),
            _event("2026-12-20T09:00:00Z", "WAVE"),
        ],
    )

    result = invoke("orchestra", ["view", "stops", "--phase", "alpha"], root)

    assert result.code == 0, result.err
    assert "code 1 1" in result.out
    assert "runner" not in result.out


def test_stops_view_json_prints_the_same_rows(tmp_path: Path) -> None:
    project = make_project(tmp_path / "repo")
    root = project.project_root
    _write(
        root,
        "alpha",
        [
            _event("2026-12-20T10:00:00Z", "FAULT", owner="contract"),
            _event("2026-12-20T12:00:00Z", "JOB"),
        ],
    )

    text = invoke("orchestra", ["view", "stops"], root)
    payload = invoke("orchestra", ["view", "stops", "--json"], root)

    assert text.code == 0, text.err
    assert payload.code == 0, payload.err
    rows = json.loads(payload.out)
    assert rows == [{"owner": "contract", "count": 1, "hours": 2.0}]
    assert "contract 1 2" in text.out


def test_stops_view_empty_repository_prints_no_owner_rows(tmp_path: Path) -> None:
    Git(tmp_path).text("init")

    result = invoke("orchestra", ["view", "stops"], tmp_path)
    payload = invoke("orchestra", ["view", "stops", "--json"], tmp_path)

    assert result.code == 0, result.err
    assert result.out.strip() == "owner count hours"
    assert payload.code == 0, payload.err
    assert json.loads(payload.out) == []


def test_stops_view_unreadable_event_file_names_the_file(tmp_path: Path) -> None:
    root = tmp_path
    Git(root).text("init")
    path = events_path(root, "alpha")
    path.parent.mkdir(parents=True)
    path.write_text("not json\n", encoding="utf-8")

    result = invoke("orchestra", ["view", "stops"], root)

    assert result.code == 1
    assert str(path) in result.err


def test_stops_view_reports_directory_at_event_file_path(tmp_path: Path) -> None:
    Git(tmp_path).text("init")
    path = events_path(tmp_path, "alpha")
    path.mkdir(parents=True)

    result = invoke("orchestra", ["view", "stops"], tmp_path)

    assert result.code == 1
    assert str(path) in result.err


def test_stops_view_reads_environment_and_legacy_owners(tmp_path: Path) -> None:
    Git(tmp_path).text("init")
    _write(
        tmp_path,
        "alpha",
        [
            _event("2026-12-20T10:00:00Z", "BLOCKED", owner="environment"),
            _event("2026-12-20T11:00:00Z", "BLOCKED", owner="outside-the-diff"),
        ],
    )

    assert owner_stops(tmp_path, phase="alpha") == (
        OwnerStops(owner="environment", count=1, hours=1.0),
        OwnerStops(owner="outside-the-diff", count=1, hours=0.0),
    )
