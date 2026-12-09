from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.canon.extensions import list_plugins
from orchestra.canon.index import RecordIndex
from orchestra.canon.project import Project, open_store
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.validation import ValidationError, record_errors
from orchestra.tuner.evidence.check_run_rules import tuner_rules


@pytest.fixture
def project(store: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    monkeypatch.delenv("CANON_STORE", raising=False)
    opened = open_store(store)
    opened.create(
        record_type="score:effort",
        subject="alpha",
        payload={"goal": "g", "kind": "deliver"},
        body="## Goal\n\ng\n\n## Done\n\nd",
    )
    opened.create(
        record_type="score:phase",
        subject="p1",
        payload={"title": "t", "ordinal": 1, "effort": "alpha"},
        body="## Problem\n\np\n\n## Approach\n\na\n\n## Exit criteria\n\ne",
    )
    return opened


def _check_run(criterion_id: str, **extra: str) -> JsonObject:
    return {
        "criterion_id": criterion_id,
        "revision": "abc123",
        "result": "pass",
        "effort": "alpha",
        "method": "check",
        "signed_by": "",
        **extra,
    }


def test_tuner_rules_plugin_is_registered() -> None:
    assert any(plugin.plugin_id == "tuner.rules" for plugin in list_plugins("canon.rules"))


def test_r_criterion_write_requires_non_empty_phase(project: Project) -> None:
    for bad in (_check_run("R1"), _check_run("R2", phase="  ")):
        with pytest.raises(ValidationError, match="phase"):
            project.create(record_type="tuner:check-run", subject="p1-r", payload=bad)


def test_r_criterion_write_accepts_phase_and_non_r_omits_it(project: Project) -> None:
    r_run = project.create(
        record_type="tuner:check-run", subject="p1-r1", payload=_check_run("R1", phase="p1")
    )
    other = project.create(
        record_type="tuner:check-run", subject="nightly", payload=_check_run("nightly-ok")
    )
    assert r_run["payload"]["phase"] == "p1"
    assert "phase" not in other["payload"]
    assert project.validate() == []


def test_for_write_flag_gates_tuner_rule_independently_of_allow_retired(project: Project) -> None:
    record = Record(
        id="run-1",
        record_type="tuner:check-run",
        subject="p1-r1",
        lifecycle_state="recorded",
        payload=_check_run("R1"),
        relationships={},
        recorded_at="2026-01-01T00:00:00Z",
        revision="1",
    )
    index = RecordIndex(project.records())
    assert list(tuner_rules(record, lambda _t, _s: None, for_write=False)) == []
    assert list(tuner_rules(record, lambda _t, _s: None, for_write=True)) != []
    assert (
        record_errors(project.schemas(), record, index, allow_retired=True, for_write=False) == []
    )
    assert record_errors(project.schemas(), record, index, allow_retired=True, for_write=True) != []
