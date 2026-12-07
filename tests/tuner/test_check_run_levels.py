from __future__ import annotations

import json
from importlib import resources

import pytest

from orchestra.canon.types import JsonObject, Record
from orchestra.tuner.evidence.levels import CheckKind, build_check_run_payload
from orchestra.tuner.evidence.records import read_check_run


def _build(kind: CheckKind, **extra: object) -> JsonObject:
    args: dict[str, object] = {
        "subject": "demo",
        "check": "ruff-check",
        "kind": kind,
        "trigger": "task-close",
        "levels": ("task",),
        "revision": "abc123",
        "result": "pass",
        "effort": "e1",
        "phase": "demo",
        **extra,
    }
    return build_check_run_payload(**args)  # type: ignore[arg-type]


def _record(payload: JsonObject) -> Record:
    return Record(
        id="run-1",
        record_type="tuner:check-run",
        subject="demo",
        payload=payload,
        lifecycle_state="active",
        relationships={},
        revision="sha256:1",
        recorded_at="2026-01-01T00:00:00Z",
    )


@pytest.mark.parametrize(
    ("kind", "evidence_kind", "method"),
    [
        ("static", "static", "check"),
        ("dynamic", "runtime", "check"),
        ("review", "review", "review"),
        ("human", "other", "manual"),
    ],
)
def test_builder_maps_kind_to_evidence_kind_and_method(
    kind: CheckKind, evidence_kind: str, method: str
) -> None:
    payload = _build(kind)
    assert payload["evidence_kind"] == evidence_kind
    assert payload["method"] == method


@pytest.mark.parametrize("kind", ["static", "dynamic", "review", "human"])
def test_builder_names_criterion_check_level_revision_and_result(kind: CheckKind) -> None:
    payload = _build(kind, levels=("task", "land"))
    assert payload["criterion_id"] == "demo-ruff-check"
    assert payload["check"] == "ruff-check"
    assert payload["trigger"] == "task-close"
    assert payload["levels"] == ["task", "land"]
    assert payload["revision"] == "abc123"
    assert payload["result"] == "pass"
    assert payload["signed_by"] == "orchestra levels"


def test_builder_omits_timed_out_when_the_check_did_not_time_out() -> None:
    assert "timed_out" not in _build("static", exit_code=0)


def test_builder_records_a_timeout_as_fail_with_exit_code_124() -> None:
    payload = _build("dynamic", result="pass", timed_out=True, duration_s=30.0)
    assert payload["result"] == "fail"
    assert payload["timed_out"] is True
    assert payload["exit_code"] == 124
    assert payload["duration_s"] == 30.0


def test_built_payload_reads_as_a_check_run() -> None:
    run = read_check_run(_record(_build("static", exit_code=0)), 1)
    assert run.criterion_id == "demo-ruff-check"
    assert run.signed_by == "orchestra levels"


def test_old_check_run_without_the_new_fields_stays_readable() -> None:
    old: JsonObject = {
        "criterion_id": "acc-1",
        "revision": "abc123",
        "result": "pass",
        "signed_by": "",
        "method": "check",
        "effort": "ef",
    }
    run = read_check_run(_record(old), 1)
    assert run.criterion_id == "acc-1"
    assert run.result == "pass"


def test_schema_declares_the_new_fields_as_optional() -> None:
    text = resources.files("orchestra.tuner.schemas").joinpath("tuner.json").read_text()
    fields = json.loads(text)["types"]["check-run"]["fields"]
    for name in ("trigger", "levels", "check", "timed_out"):
        assert fields[name].get("optional") is True, name
