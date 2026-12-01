from __future__ import annotations

import re
from pathlib import Path

from dashboard.backend.backlog import DISMISS_REASONS
from orchestra.canon.schema import SchemaSet, load_module
from orchestra.canon.types import JsonObject
from orchestra.canon.validation import payload_errors

REPO_ROOT = Path(__file__).resolve().parents[1]
COMPOSER_JSON = REPO_ROOT / "orchestra" / "composer" / "schemas" / "composer.json"
REASONS = ["duplicate", "done-elsewhere", "obsolete", "wont-do", "superseded", "unrecorded"]


def _errors(payload: JsonObject, field: str) -> list[str]:
    schemas = SchemaSet({"composer": load_module(COMPOSER_JSON)})
    record: JsonObject = {"id": "<r>", "payload": {"status": "dismissed", **payload}}
    errors = payload_errors(schemas, None, schemas.get("composer:idea"), record)
    return [error for error in errors if f"'{field}'" in error or f".{field}" in error]


def test_dismissed_reason_values() -> None:
    for reason in REASONS:
        assert not _errors({"dismissed_reason": reason}, "dismissed_reason")
    assert _errors({"dismissed_reason": "bogus"}, "dismissed_reason")
    assert _errors({"dismissed_reason": ["duplicate"]}, "dismissed_reason")
    assert not _errors({}, "dismissed_reason")


def test_replaced_by_references_an_idea() -> None:
    schemas = SchemaSet({"composer": load_module(COMPOSER_JSON)})
    field = schemas.get("composer:idea").fields["replaced_by"]
    assert field["ref"] == "composer:idea"
    assert field["optional"] is True
    assert not _errors({}, "replaced_by")


def _offered_reasons() -> list[str]:
    schemas = SchemaSet({"composer": load_module(COMPOSER_JSON)})
    values = schemas.get("composer:idea").fields["dismissed_reason"]["enum"]
    assert isinstance(values, list)
    return [value for value in values if isinstance(value, str) and value != "unrecorded"]


def test_backend_dismiss_reasons_match_the_schema() -> None:
    assert list(DISMISS_REASONS) == _offered_reasons()


def test_frontend_dismiss_reasons_match_the_schema() -> None:
    source = (REPO_ROOT / "dashboard" / "frontend" / "src" / "actions.ts").read_text()
    block = re.search(r"DISMISS_REASONS = \[(.*?)\]", source, re.S)
    assert block is not None
    assert re.findall(r'"([^"]+)"', block.group(1)) == _offered_reasons()
