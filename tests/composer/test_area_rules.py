from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from test_idea_rules import _canon, _output, idea_rules_env, store  # noqa: F401

from orchestra.canon.types import JsonValue, Record
from orchestra.composer.idea_rules import composer_rules


def _record(
    record_type: str,
    subject: str,
    payload: Mapping[str, JsonValue],
    lifecycle_state: str = "active",
) -> Record:
    return {
        "id": f"rec-{subject}",
        "record_type": record_type,
        "subject": subject,
        "payload": dict(payload),
        "lifecycle_state": lifecycle_state,
        "relationships": {},
        "revision": "sha256:" + "0" * 64,
        "recorded_at": "2026-01-01T00:00:00+00:00",
    }


def _area(subject: str, **payload: JsonValue) -> Record:
    return _record("composer:area", subject, {"title": subject, **payload})


AREAS = {
    "old": _area("old", status="retired", replaced_by="new"),
    "new": _area("new"),
    "stale": _area("stale", status="retired", replaced_by="old"),
}


def _resolve(record_type: str, subject: str) -> Record | None:
    return AREAS.get(subject) if record_type == "composer:area" else None


def _errors(record: Record, referrers: list[Record] | None = None) -> list[str]:
    def found(record_type: str, field: str, value: str) -> list[Record]:
        return [
            r
            for r in referrers or []
            if r["record_type"] == record_type and r["payload"].get(field) == value
        ]

    return list(composer_rules(record, _resolve, found))


def test_area_can_be_retired_with_a_replacement() -> None:
    assert _errors(_area("old", status="retired", replaced_by="new")) == []
    assert _errors(_area("new", status="active")) == []
    missing = _errors(_area("old", status="retired"))
    assert any("replaced_by" in error for error in missing), missing
    itself = _errors(_area("old", status="retired", replaced_by="old"))
    assert any("itself" in error for error in itself), itself
    chained = _errors(_area("x", status="retired", replaced_by="stale"))
    assert any("retired" in error and "stale" in error for error in chained), chained
    unretired = _errors(_area("x", replaced_by="new"))
    assert any("replaced_by" in error and "retired" in error for error in unretired), unretired
    active = _errors(_area("x", status="active", replaced_by="new"))
    assert any("replaced_by" in error for error in active), active
    superseded = _record("composer:area", "old", {"status": "retired"}, "superseded")
    assert _errors(superseded) == []


def test_placement_at_a_retired_area_is_rejected(
    store: Path,  # noqa: F811
    idea_rules_env: dict[str, str],  # noqa: F811
) -> None:
    errors = _errors(_record("composer:placement", "p", {"area": "old"}))
    assert len(errors) == 1 and "old" in errors[0] and "new" in errors[0], errors
    assert _errors(_record("composer:placement", "p", {"area": "new"})) == []
    assert _errors(_record("composer:placement", "p", {"area": "unknown"})) == []

    for subject in ("legacy", "successor"):
        created = _canon(
            store,
            idea_rules_env,
            "create",
            "--type",
            "composer:area",
            "--subject",
            subject,
            "--payload",
            json.dumps({"title": subject}),
            "--body",
            "## Scope\n\nAll of it.",
        )
        assert created.returncode == 0, _output(created)
    retired = _canon(
        store,
        idea_rules_env,
        "supersede",
        "--type",
        "composer:area",
        "--subject",
        "legacy",
        "--payload",
        json.dumps({"title": "legacy", "status": "retired", "replaced_by": "successor"}),
    )
    assert retired.returncode == 0, _output(retired)
    rejected = _canon(
        store,
        idea_rules_env,
        "create",
        "--type",
        "composer:placement",
        "--subject",
        "placed",
        "--payload",
        json.dumps({"area": "legacy"}),
    )
    assert rejected.returncode != 0, _output(rejected)
    assert "legacy" in _output(rejected) and "successor" in _output(rejected)
    accepted = _canon(
        store,
        idea_rules_env,
        "create",
        "--type",
        "composer:placement",
        "--subject",
        "placed-ok",
        "--payload",
        json.dumps({"area": "successor"}),
    )
    assert accepted.returncode == 0, _output(accepted)


def test_idea_or_product_item_at_a_retired_area_is_rejected() -> None:
    def idea(area: str, lifecycle_state: str = "active") -> Record:
        payload = {"status": "open", "kind": "deliver", "area": area}
        return _record("composer:idea", "i", payload, lifecycle_state)

    def item(area: str) -> Record:
        payload = {"title": "t", "description": "d", "area": area, "status": "current"}
        return _record("composer:product-item", "item", payload)

    for retired in (idea("old"), item("old")):
        errors = _errors(retired)
        assert len(errors) == 1 and "old" in errors[0] and "new" in errors[0], errors
    assert _errors(idea("new")) == []
    assert _errors(item("new")) == []
    assert list(composer_rules(idea("old"), lambda _t, _s: None, lambda _t, _f, _v: [])) == []
    assert _errors(idea("old", "superseded")) == []


def test_retiring_an_area_still_in_use_is_rejected() -> None:
    placement = _record("composer:placement", "p", {"area": "x"})
    item = _record("composer:product-item", "item", {"area": "x"})
    open_idea = _record("composer:idea", "i", {"status": "open", "kind": "deliver", "area": "x"})
    dismissed = _record(
        "composer:idea",
        "d",
        {"status": "dismissed", "dismissed_reason": "wont-do", "area": "x"},
    )
    retiring = _area("x", status="retired", replaced_by="new")
    errors = _errors(retiring, [placement, item, open_idea, dismissed])
    assert len(errors) == 1, errors
    for named in ("p", "item", "i"):
        assert named in errors[0], errors
    assert "composer:idea d" not in errors[0], errors
    assert _errors(retiring, [dismissed]) == []
    assert _errors(retiring, []) == []


def test_dismissed_idea_at_a_retired_area_is_accepted() -> None:
    payload = {"status": "dismissed", "dismissed_reason": "wont-do", "area": "old"}
    assert _errors(_record("composer:idea", "i", payload)) == []
