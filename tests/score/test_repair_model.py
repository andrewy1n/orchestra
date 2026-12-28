from __future__ import annotations

from orchestra.canon.types import JsonObject, Record
from orchestra.score.planning.phase import read_phase
from orchestra.score.planning.repair import linked_repairs, read_repair, repair_section


def _record(kind: str, payload: JsonObject, body: str) -> Record:
    return Record(
        id=kind,
        record_type=f"score:{kind}",
        subject=kind,
        payload=payload,
        body=body,
        lifecycle_state="active",
        revision="1",
        recorded_at="",
        relationships={},
    )


def test_repair_model_defaults() -> None:
    raw = _record(
        "repair",
        {"effort": "workflow", "title": "Wrong result", "source": "manual"},
        "## Observed\n\nZero\n\n## Expected\n\nOne",
    )
    repair = read_repair(raw)
    assert (repair.observed, repair.expected, repair.proof) == ("Zero", "One", "regression")
    assert (repair.repro, repair.cause, repair.regression_test, repair.resolution) == (
        None,
        None,
        None,
        None,
    )
    text = repair_section(linked_repairs(["repair"], [raw]), [raw])
    assert "**Observed**\n\nZero" in text
    assert "**Expected**\n\nOne" in text


def test_phase_model_reads_optional_repair_links() -> None:
    payload: JsonObject = {"title": "Fix behaviors", "ordinal": 1, "effort": "workflow"}
    assert read_phase(_record("phase", payload, "")).repairs == ()
    payload.update({"repairs": ["wrong-result", "missing-message"]})
    assert read_phase(_record("phase", payload, "")).repairs == ("wrong-result", "missing-message")
