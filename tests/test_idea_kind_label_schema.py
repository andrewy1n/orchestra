from __future__ import annotations

from pathlib import Path

from orchestra.canon.schema import SchemaSet, load_module
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.validation import payload_errors

COMPOSER_JSON = (
    Path(__file__).resolve().parents[1] / "orchestra" / "composer" / "schemas" / "composer.json"
)
LABELS: list[JsonValue] = ["performance", "flake", "refactor", "tooling", "security", "docs"]


def _errors(payload: JsonObject, field: str) -> list[str]:
    schemas = SchemaSet({"composer": load_module(COMPOSER_JSON)})
    record: JsonObject = {"id": "<r>", "payload": {"status": "open", **payload}}
    errors = payload_errors(
        schemas, None, schemas.get("composer:idea"), record, allow_retired=False
    )
    return [error for error in errors if f"'{field}'" in error or f".{field}" in error]


def test_idea_kind_values() -> None:
    for kind in ("deliver", "repair", "evaluate"):
        assert not _errors({"kind": kind}, "kind")
    assert _errors({"kind": "incidental"}, "kind")
    assert _errors({"kind": "bogus"}, "kind")
    assert not _errors({}, "kind")


def test_idea_labels_values() -> None:
    assert not _errors({"labels": LABELS}, "labels")
    assert not _errors({}, "labels")
    assert _errors({"labels": ["flake", "bogus"]}, "labels")
    assert _errors({"labels": "flake"}, "labels")


def test_idea_purpose_defines_labels() -> None:
    purpose = SchemaSet({"composer": load_module(COMPOSER_JSON)}).get("composer:idea").purpose
    for label in LABELS:
        assert f"`{label}`" in purpose or f"{label}:" in purpose
    assert "nondeterministic failure" in purpose
    assert "speed, size, or resource use" in purpose
    assert "written documentation only" in purpose
