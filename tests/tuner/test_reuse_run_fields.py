from __future__ import annotations

from importlib import resources

import pytest

from orchestra.canon.schema import SchemaSet, parse_module
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.validation import payload_errors
from orchestra.conductor.verification.evidence.head_evidence import (
    EvidenceIndex,
    criterion_runner_at_head,
)
from orchestra.tuner.evidence.levels import build_check_run_payload
from orchestra.tuner.evidence.records import read_check_run

DIGEST = "sha256:" + "a" * 64


def _build(**extra: object) -> JsonObject:
    args: dict[str, object] = {
        "subject": "demo",
        "check": "ruff-check",
        "kind": "static",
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


def _schemas() -> SchemaSet:
    text = resources.files("orchestra.tuner.schemas").joinpath("tuner.json").read_text()
    return SchemaSet({"tuner": parse_module(text, "tuner.json")})


def _schema_errors(payload: JsonObject) -> list[str]:
    schemas = _schemas()
    errors = payload_errors(
        schemas, None, schemas.types["tuner:check-run"], _record(payload), allow_retired=False
    )
    return [error for error in errors if "requires an index" not in error]


def test_skip_with_reason_writes_skip_reason_and_result_skip() -> None:
    payload = _build(result="skip", skip_reason="no changed path in scope")
    assert payload["result"] == "skip"
    assert payload["skip_reason"] == "no changed path in scope"


@pytest.mark.parametrize("reason", [None, "", "   "])
def test_skip_without_a_reason_is_rejected(reason: str | None) -> None:
    extra: dict[str, object] = {"result": "skip"}
    if reason is not None:
        extra["skip_reason"] = reason
    with pytest.raises(ValueError):
        _build(**extra)


def test_skip_record_validates_against_the_schema() -> None:
    payload = _build(result="skip", skip_reason="no changed path in scope")
    assert _schema_errors(payload) == []


def test_skip_record_reads_back_as_a_check_run_with_result_skip() -> None:
    payload = _build(result="skip", skip_reason="no changed path in scope")
    assert read_check_run(_record(payload), 1).result == "skip"


def test_skip_is_not_treated_as_pass_by_the_gate_pass_test() -> None:
    payload = _build(result="skip", skip_reason="no changed path in scope")
    payload["runner"] = "orchestra"
    record = _record(payload)
    answer = criterion_runner_at_head(EvidenceIndex([record]), "demo-ruff-check", None)
    assert answer.holds is False
    assert answer.run == record
    assert "skip" in answer.reason


def test_reused_result_writes_reused_from_naming_the_original_record() -> None:
    payload = _build(reused_from="run-0")
    assert payload["reused_from"] == "run-0"


@pytest.mark.parametrize("original", ["", "   "])
def test_reused_without_reused_from_is_rejected(original: str) -> None:
    with pytest.raises(ValueError):
        _build(reused_from=original)


def test_reused_record_with_reused_from_validates_against_the_schema() -> None:
    payload = _build(reused_from="run-0")
    assert _schema_errors(payload) == []


def test_reused_record_writes_digest_and_signature_fields() -> None:
    payload = _build(
        reused_from="run-0",
        execution_digest=DIGEST,
        scope_digest="sha256:" + "b" * 64,
        signature="sig-1",
    )
    assert payload["execution_digest"] == DIGEST
    assert payload["scope_digest"] == "sha256:" + "b" * 64
    assert payload["signature"] == "sig-1"
    assert _schema_errors(payload) == []


def test_reused_record_omits_new_fields_when_not_given() -> None:
    payload = _build()
    for name in ("execution_digest", "scope_digest", "signature", "reused_from", "skip_reason"):
        assert name not in payload


def test_schema_declares_the_reuse_fields_as_optional_and_old_record_stays_valid() -> None:
    text = resources.files("orchestra.tuner.schemas").joinpath("tuner.json").read_text()
    fields = _schemas().types["tuner:check-run"].fields
    assert text
    for name in (
        "phase",
        "execution_digest",
        "scope_digest",
        "signature",
        "reused_from",
        "skip_reason",
    ):
        assert fields[name].get("optional") is True, name


def test_old_record_without_the_new_fields_still_validates() -> None:
    old: JsonObject = {
        "criterion_id": "acc-1",
        "revision": "abc123",
        "result": "pass",
        "effort": "e1",
        "method": "check",
        "signed_by": "orchestra levels",
    }
    assert _schema_errors(old) == []
    assert read_check_run(_record(old), 1).result == "pass"
