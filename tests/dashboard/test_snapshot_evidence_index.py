from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from canon_support import make_project

from dashboard.backend import phase as phase_mod
from orchestra.canon import record as record_mod
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.verification import requirements
from orchestra.conductor.verification.requirements import RequirementStatus
from orchestra.views.read import phase as snapshot_phase
from orchestra.views.read.snapshot import load_snapshot


def _create(
    project: Project,
    record_type: str,
    subject: str,
    payload: JsonObject,
    body: str | None = None,
) -> Record:
    if body is None:
        body = "\n\n".join(
            f"## {name}\n\nText." for name in project.schemas().types[record_type].sections
        )
    return project.create(record_type=record_type, subject=subject, payload=payload, body=body)


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    moment = datetime(2026, 11, 1, tzinfo=timezone.utc)

    def now() -> str:
        nonlocal moment
        moment += timedelta(seconds=1)
        return moment.isoformat()

    monkeypatch.setattr(record_mod, "now", now)
    project = make_project(tmp_path)
    _create(project, "score:effort", "e", {"goal": "Ship", "kind": "deliver"})
    for ordinal, name in enumerate(("finished", "current"), 1):
        phase = _create(
            project,
            "score:phase",
            name,
            {"title": name, "ordinal": ordinal, "effort": "e", "weight": "light"},
            "## Problem\n\nP\n\n## Approach\n\nA\n\n## Exit criteria\n\nE\n\n"
            "## Requirements\n\nR1: First.\nR2: Second.\n",
        )
        phase = project.update(phase["id"], transition="in_progress")
        if name == "finished":
            project.update(phase["id"], transition="done")
        for requirement in ("R1", "R2"):
            for result in ("fail", "pass") if name == "finished" else ("fail",):
                _create(
                    project,
                    "tuner:check-run",
                    f"{name}-{requirement}-{result}",
                    {
                        "phase": "p",
                        "criterion_id": requirement,
                        "revision": "abc",
                        "result": result,
                        "effort": "e",
                        "method": "check",
                        "signed_by": "",
                        "requirement": requirement,
                    },
                )
    return project


def test_snapshot_preserves_finished_phase_evidence_and_legacy_checks(project: Project) -> None:
    view = next(e for e in load_snapshot(project).efforts if e.effort == "e")
    finished = next(p for p in view.phases if p.subject == "finished")
    detail = phase_mod.load_phase_detail(project, "e", "finished")
    assert finished.state == "done"
    assert finished.evidence is not None
    assert finished.evidence == detail.evidence
    assert [r.status for r in finished.evidence.requirements] == ["unverified", "unverified"]
    assert all(r.latest_check is None for r in finished.evidence.requirements)
    current = next(p for p in view.phases if p.subject == "current")
    assert current.evidence is not None
    assert all(r.latest_check is None for r in current.evidence.requirements)


@pytest.mark.parametrize("reader", ["snapshot", "phase"])
def test_evidence_derivation_scans_only_the_requested_phase(
    project: Project, monkeypatch: pytest.MonkeyPatch, reader: str
) -> None:
    seen: list[tuple[str, list[Record]]] = []
    original = requirements.requirement_status

    def observe(
        records: list[Record], phase: str, head: str | None = None
    ) -> dict[str, RequirementStatus]:
        seen.append((phase, records))
        return original(records, phase, head)

    monkeypatch.setattr(snapshot_phase, "requirement_status", observe)
    monkeypatch.setattr(requirements, "requirement_status", observe)
    if reader == "snapshot":
        load_snapshot(project)
    else:
        phase_mod.load_phase_detail(project, "e", "finished")
    assert seen
    for _phase, records in seen:
        assert not any(r["record_type"] == "score:acceptance" for r in records)


@pytest.mark.parametrize("reader", ["snapshot", "phase"])
def test_evidence_derives_requirement_status_once_per_phase(
    project: Project, monkeypatch: pytest.MonkeyPatch, reader: str
) -> None:
    calls: Counter[str] = Counter()
    original = requirements.requirement_status

    def observe(
        records: list[Record], phase: str, head: str | None = None
    ) -> dict[str, RequirementStatus]:
        calls[phase] += 1
        return original(records, phase, head)

    monkeypatch.setattr(snapshot_phase, "requirement_status", observe)
    monkeypatch.setattr(requirements, "requirement_status", observe)
    if reader == "snapshot":
        load_snapshot(project)
        assert calls == {"finished": 1, "current": 1}
    else:
        phase_mod.load_phase_detail(project, "e", "finished")
        assert calls == {"finished": 1}


def test_evidence_breaks_equal_timestamp_checks_by_write_order(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(record_mod, "now", lambda: "2026-11-02T00:00:00+00:00")
    for name, criterion, result in (
        ("legacy-tie", "R1", "fail"),
        ("multi-tie", "R1", "pass"),
    ):
        _create(
            project,
            "tuner:check-run",
            name,
            {
                "phase": "p",
                "criterion_id": criterion,
                "revision": "abc",
                "result": result,
                "effort": "e",
                "method": "check",
                "signed_by": "",
                "requirement": "R1",
            },
        )
    evidence = phase_mod.load_phase_detail(project, "e", "finished").evidence
    assert evidence is not None
    rows = {row.id: row for row in evidence.requirements}
    assert rows["R1"].latest_check is None
    assert rows["R1"].status == "unverified"
    assert rows["R2"].status == "unverified"
    snapshot = load_snapshot(project)
    row = next(p for e in snapshot.efforts for p in e.phases if p.subject == "finished")
    assert row.evidence == evidence


def _envelope(record_type: str, record_id: str, subject: str, payload: JsonObject) -> Record:
    return {
        "id": record_id,
        "record_type": record_type,
        "subject": subject,
        "payload": payload,
        "lifecycle_state": "active",
        "relationships": {},
        "revision": "r",
        "recorded_at": "2026-11-01T00:00:00Z",
    }


def test_evidence_index_keeps_no_phase_under_none() -> None:
    bare = _envelope(
        "score:acceptance",
        "acc-bare",
        "bare",
        {"method": "check", "phase": "", "effort": "e", "verify_command": "true"},
    )
    named = _envelope(
        "score:acceptance",
        "acc-named",
        "named",
        {"method": "check", "phase": "p", "effort": "e", "verify_command": "true"},
    )
    bare_check = _envelope(
        "tuner:check-run",
        "run-bare",
        "bare-check",
        {
            "criterion_id": bare["id"],
            "revision": "abc",
            "result": "pass",
            "effort": "e",
            "method": "check",
            "signed_by": "",
        },
    )
    named_check = _envelope(
        "tuner:check-run",
        "run-named",
        "named-check",
        {
            "criterion_id": named["id"],
            "revision": "abc",
            "result": "pass",
            "effort": "e",
            "method": "check",
            "signed_by": "",
        },
    )
    other = _envelope(
        "tuner:check-run",
        "run-other",
        "other-check",
        {
            "criterion_id": "missing",
            "revision": "abc",
            "result": "pass",
            "effort": "e",
            "method": "check",
            "signed_by": "",
        },
    )
    by_phase, checks = snapshot_phase.evidence_records_by_phase(
        [bare, named], [bare_check, named_check, other]
    )

    assert [record["id"] for record in by_phase[None]] == ["acc-bare"]
    assert [record["id"] for record in checks[None]] == ["run-bare"]
    assert "" not in by_phase
    assert [record["id"] for record in by_phase["p"]] == ["acc-named"]
    assert [record["id"] for record in checks["p"]] == ["run-named"]
