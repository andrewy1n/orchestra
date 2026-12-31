from __future__ import annotations

from pathlib import Path

from orchestra.canon.schema import SchemaSet, load_module
from orchestra.composer.idea import DISMISS_REASONS

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSER_JSON = REPO_ROOT / "orchestra" / "composer" / "schemas" / "composer.json"


def _offered_reasons() -> list[str]:
    schemas = SchemaSet({"composer": load_module(COMPOSER_JSON)})
    values = schemas.get("composer:idea").fields["dismissed_reason"]["enum"]
    assert isinstance(values, list)
    return [
        value
        for value in values
        if isinstance(value, str) and value not in ("unrecorded", "answered")
    ]


def test_dismiss_reasons_match_the_schema() -> None:
    assert list(DISMISS_REASONS) == _offered_reasons()
