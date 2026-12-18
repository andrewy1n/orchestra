from __future__ import annotations

import json
from pathlib import Path

from orchestra.canon.schema import SchemaSet, load_module
from orchestra.canon.types import JsonObject
from orchestra.canon.validation import payload_errors

SCORE_JSON = Path(__file__).resolve().parents[2] / "orchestra" / "score" / "schemas" / "score.json"
KINDS = ["deliver", "repair", "evaluate", "incidental"]


def _schemas() -> SchemaSet:
    return SchemaSet({"score": load_module(SCORE_JSON)})


def _kind_errors(record_type: str, payload: JsonObject) -> list[str]:
    schemas = _schemas()
    record: JsonObject = {"id": "<r>", "payload": payload}
    errors = payload_errors(schemas, None, schemas.get(record_type), record, allow_retired=False)
    return [error for error in errors if "'kind'" in error]


def test_kind_declared_once() -> None:
    module = load_module(SCORE_JSON)
    assert module.get("enums") == {"kind": KINDS}
    schemas = _schemas()
    for record_type in ("score:effort", "score:work-item"):
        assert schemas.get(record_type).fields["kind"] == {"enum_ref": "kind", "optional": True}


def test_effort_and_work_item_reject_unknown_kind() -> None:
    assert _kind_errors("score:effort", {"goal": "g", "kind": "bogus"})
    assert _kind_errors("score:work-item", {"title": "t", "kind": "bogus"})
    for kind in KINDS:
        assert not _kind_errors("score:effort", {"goal": "g", "kind": kind})
        assert not _kind_errors("score:work-item", {"title": "t", "kind": kind})


def test_missing_kind_passes() -> None:
    assert not _kind_errors("score:effort", {"goal": "g"})
    assert not _kind_errors("score:work-item", {"title": "t"})


def test_blank_kind_is_refused_without_allow_empty() -> None:
    assert _kind_errors("score:effort", {"goal": "g", "kind": ""})
    assert _kind_errors("score:work-item", {"title": "t", "kind": ""})


def test_blank_kind_passes_with_allow_empty() -> None:
    module = json.loads(SCORE_JSON.read_text())
    module["types"]["work-item"]["fields"]["kind"] = {
        "enum_ref": "kind",
        "optional": True,
        "allow_empty": True,
    }
    schemas = SchemaSet({"score": module})
    record: JsonObject = {"id": "<r>", "payload": {"title": "t", "kind": ""}}
    errors = payload_errors(
        schemas, None, schemas.get("score:work-item"), record, allow_retired=False
    )
    assert not [error for error in errors if "'kind'" in error]
