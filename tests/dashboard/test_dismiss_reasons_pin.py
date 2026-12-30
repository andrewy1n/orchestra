from __future__ import annotations

import re
from pathlib import Path

from dashboard.backend.backlog import DISMISS_REASONS
from orchestra.canon.schema import SchemaSet, load_module

REPO_ROOT = Path(__file__).resolve().parents[2]
COMPOSER_JSON = REPO_ROOT / "orchestra" / "composer" / "schemas" / "composer.json"
ACTIONS_TS = REPO_ROOT / "dashboard" / "frontend" / "src" / "actions.ts"


def _offered_reasons() -> list[str]:
    schemas = SchemaSet({"composer": load_module(COMPOSER_JSON)})
    values = schemas.get("composer:idea").fields["dismissed_reason"]["enum"]
    assert isinstance(values, list)
    return [
        value
        for value in values
        if isinstance(value, str) and value not in ("unrecorded", "answered")
    ]


def test_backend_dismiss_reasons_match_the_schema() -> None:
    assert list(DISMISS_REASONS) == _offered_reasons()


def test_frontend_dismiss_reasons_match_the_schema() -> None:
    block = re.search(r"DISMISS_REASONS = \[(.*?)\]", ACTIONS_TS.read_text(), re.S)
    assert block is not None
    assert re.findall(r'"([^"]+)"', block.group(1)) == _offered_reasons()
