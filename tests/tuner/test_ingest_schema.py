from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.canon.project import Project, open_store
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.canon.validation import ValidationError


@pytest.fixture
def project(store: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    monkeypatch.delenv("CANON_STORE", raising=False)
    opened = open_store(store)
    _create(opened, "score:effort", "alpha", {"goal": "g", "kind": "deliver"})
    _create(opened, "score:phase", "p1", {"title": "t", "ordinal": 1, "effort": "alpha"})
    return opened


def _create(project: Project, record_type: str, subject: str, payload: JsonObject) -> Record:
    sections = project.schemas().types[record_type].sections
    body = "\n\n".join(f"## {name}\n\nText." for name in sections)
    return project.create(record_type=record_type, subject=subject, payload=payload, body=body)


def _check_run(**changes: JsonValue) -> JsonObject:
    return {
        "criterion_id": "nightly-good",
        "revision": "abc123",
        "result": "pass",
        "method": "check",
        "signed_by": "orchestra levels",
        "effort": "",
        "phase": "p1",
        **changes,
    }


def _finding(**changes: JsonValue) -> JsonObject:
    return {
        "claim": "c",
        "basis": "b",
        "invalidated_when": "i",
        "needs": "none",
        "effort": "alpha",
        **changes,
    }


def _escape(**changes: JsonValue) -> JsonObject:
    return {
        "check": "good",
        "level": "nightly",
        "revision": "abc123",
        "earlier_levels": ["task", "land"],
        **changes,
    }


def test_check_run_accepts_an_empty_effort(project: Project) -> None:
    record = _create(project, "tuner:check-run", "nightly", _check_run())
    assert record["payload"]["effort"] == ""
    assert project.validate() == []


def test_check_run_accepts_omitted_phase_for_non_r_criterion(project: Project) -> None:
    payload = {k: v for k, v in _check_run().items() if k != "phase"}
    record = _create(project, "tuner:check-run", "nightly", payload)
    assert "phase" not in record["payload"]
    assert project.validate() == []


def test_check_run_still_rejects_an_unknown_effort(project: Project) -> None:
    with pytest.raises(ValidationError, match="effort"):
        _create(project, "tuner:check-run", "nightly", _check_run(effort="missing"))


def test_finding_accepts_an_area(project: Project) -> None:
    record = _create(project, "tuner:finding", "f1", _finding(area="levels"))
    assert record["payload"]["area"] == "levels"


def test_finding_needs_no_area(project: Project) -> None:
    assert "area" not in _create(project, "tuner:finding", "f1", _finding())["payload"]


def test_finding_area_must_be_text(project: Project) -> None:
    with pytest.raises(ValidationError, match="area"):
        _create(project, "tuner:finding", "f1", _finding(area=7))


@pytest.mark.parametrize(
    "extra",
    [{}, {"effort": "alpha", "phase": "p1"}, {"effort": ""}, {"earlier_levels": []}],
    ids=["bare", "scoped", "empty-effort", "no-earlier-level"],
)
def test_escape_is_stored(project: Project, extra: JsonObject) -> None:
    record = _create(project, "tuner:escape", "good", _escape(**extra))
    assert record["payload"] == _escape(**extra)
    assert project.validate() == []


def test_escape_is_an_event(project: Project) -> None:
    assert project.schemas().types["tuner:escape"].lifecycle.appends_only


@pytest.mark.parametrize("field", ["check", "level", "revision", "earlier_levels"])
def test_escape_requires_field(project: Project, field: str) -> None:
    payload = {name: value for name, value in _escape().items() if name != field}
    with pytest.raises(ValidationError, match=field):
        _create(project, "tuner:escape", "good", payload)


@pytest.mark.parametrize(
    ("field", "value"),
    [("earlier_levels", "task"), ("earlier_levels", [1]), ("effort", "no"), ("phase", "no")],
)
def test_escape_rejects_a_bad_value(project: Project, field: str, value: JsonValue) -> None:
    with pytest.raises(ValidationError, match=field):
        _create(project, "tuner:escape", "good", _escape(**{field: value}))
