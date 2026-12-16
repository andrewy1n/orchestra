"""Proofs for the constant costs removed from full validate."""

from __future__ import annotations

import copy
import inspect
from collections.abc import Callable

import pytest

from orchestra.canon.backend import open_backend
from orchestra.canon.extensions import list_plugins, resolve_plugin
from orchestra.canon.field_values import field_value
from orchestra.canon.index import SUPERSEDED, RecordIndex
from orchestra.canon.project import Project
from orchestra.canon.revision import with_revision
from orchestra.canon.types import JsonObject, Record, StoredOp
from orchestra.canon.validation import _rule_plugins, rule_errors
from orchestra.composer.records import AREA, IDEA, PLACEMENT, PRODUCT_ITEM
from orchestra.conductor.landing.packet_rules import PROOF_PACKET
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE

MISSING_TITLE_ID = "rec-aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1"
BAD_STATE_ID = "rec-aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2"
_ORCHESTRA = "orchestra"


def _record(
    record_id: str,
    record_type: str,
    subject: str,
    payload: JsonObject,
    *,
    lifecycle_state: str = "active",
) -> Record:
    return {
        "id": record_id,
        "record_type": record_type,
        "subject": subject,
        "payload": payload,
        "lifecycle_state": lifecycle_state,
        "relationships": {},
        "revision": "sha256:" + "0" * 64,
        "recorded_at": "2026-01-01T00:00:00+00:00",
    }


def _fixture_records() -> list[Record]:
    """Records that make built-in rules call resolve_subject and referrers."""
    return [
        _record("rec-area-live", AREA, "live-area", {"title": "Live", "status": "active"}),
        _record(
            "rec-area-old",
            AREA,
            "old-area",
            {"title": "Old", "status": "retired", "replaced_by": "live-area"},
        ),
        _record("rec-placement", PLACEMENT, "placed", {"area": "old-area"}),
        _record(
            "rec-idea",
            IDEA,
            "open-idea",
            {"status": "open", "kind": "deliver", "area": "old-area"},
        ),
        _record(
            "rec-item",
            PRODUCT_ITEM,
            "item",
            {
                "title": "Item",
                "description": "A capability",
                "status": "current",
                "area": "old-area",
            },
        ),
        _record(
            "rec-check",
            CHECK_RUN_TYPE,
            "check",
            {"criterion_id": "R1", "phase": "read-performance"},
            lifecycle_state="recorded",
        ),
        _record("rec-packet", PROOF_PACKET, "packet", {}, lifecycle_state="recorded"),
    ]


def _resolvers(
    index: RecordIndex, returned: list[Record]
) -> tuple[Callable[[str, str], Record | None], Callable[[str, str, str], list[Record]]]:
    def resolve_subject(record_type: str, subject: str) -> Record | None:
        found = index.resolve_subject(record_type, subject)
        if found is not None:
            returned.append(found)
        return found

    def referrers(record_type: str, field: str, value: str) -> list[Record]:
        found = [
            item
            for item in index.of_type(record_type)
            if item.get("lifecycle_state") != SUPERSEDED
            and item["id"] not in index.corrected
            and field_value(item, field) == value
        ]
        returned.extend(found)
        return found

    return resolve_subject, referrers


def _call_rule(
    plugin: Callable[..., object],
    record: Record,
    resolve_subject: Callable[[str, str], Record | None],
    referrers: Callable[[str, str, str], list[Record]],
    *,
    for_write: bool,
) -> None:
    params = inspect.signature(plugin).parameters
    positional = [
        param
        for param in params.values()
        if param.kind
        in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
    ]
    args: tuple[object, ...] = (
        (resolve_subject, referrers) if len(positional) >= 3 else (resolve_subject,)
    )
    kwargs: dict[str, bool] = {"for_write": for_write} if "for_write" in params else {}
    plugin(record, *args, **kwargs)


def test_builtin_rules_leave_fixture_records_unchanged() -> None:
    records = _fixture_records()
    before = copy.deepcopy(records)
    index = RecordIndex(records)
    returned: list[Record] = []
    resolve_subject, referrers = _resolvers(index, returned)
    builtins = [
        resolve_plugin("canon.rules", descriptor.plugin_id).load()
        for descriptor in list_plugins("canon.rules")
        if descriptor.distribution == _ORCHESTRA
    ]
    assert builtins
    for plugin in builtins:
        assert callable(plugin)
        params = inspect.signature(plugin).parameters
        writes = (False, True) if "for_write" in params else (False,)
        for record in records:
            for for_write in writes:
                _call_rule(plugin, record, resolve_subject, referrers, for_write=for_write)
    assert returned
    assert records == before


def test_rule_signature_is_inspected_once_per_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[object] = []
    real = inspect.signature

    def counted(target: Callable[..., object]) -> inspect.Signature:
        seen.append(target)
        return real(target)

    monkeypatch.setattr("orchestra.canon.validation.inspect.signature", counted)
    _rule_plugins.cache_clear()
    record = _record("rec-one", "alpha:task", "one", {"title": "One"}, lifecycle_state="planned")
    rule_errors(record, None)
    rule_errors(
        _record("rec-two", "alpha:task", "two", {"title": "Two"}, lifecycle_state="planned"),
        None,
    )
    loaded = [
        resolve_plugin("canon.rules", descriptor.plugin_id).load()
        for descriptor in list_plugins("canon.rules")
    ]
    assert seen == [plugin for plugin in loaded if callable(plugin)]


def test_unreadable_rule_signature_is_that_rules_error_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    real = inspect.signature
    broken: list[object] = []

    def refuse_first(target: Callable[..., object]) -> inspect.Signature:
        if not broken:
            broken.append(target)
            raise ValueError("no signature found")
        return real(target)

    monkeypatch.setattr("orchestra.canon.validation.inspect.signature", refuse_first)
    _rule_plugins.cache_clear()
    try:
        record = _record(
            "rec-one", "alpha:task", "one", {"title": "One"}, lifecycle_state="planned"
        )
        errors = rule_errors(record, None)
        plugins = _rule_plugins()
    finally:
        _rule_plugins.cache_clear()

    assert len(plugins) > 1
    assert not any("failed to load" in error for error in errors)
    assert [error for error in errors if "ValueError: no signature found" in error] == [
        f"rec-one: rule plugin {plugins[0].plugin_id!r} raised ValueError: no signature found"
    ]


def _plant(project: Project, record: Record) -> None:
    stored = with_revision({**record, "revision": ""})
    backend = open_backend(project.store_path)
    op: StoredOp = {
        "seq": 1,
        "op_id": f"golden-{stored['id']}",
        "kind": "create",
        "outcome": "accepted",
        "record": stored,
    }
    backend.import_op(stored["record_type"], stored["id"], op)
    backend.import_record(stored)


def test_validate_error_list_matches_the_golden_store(project: Project) -> None:
    _plant(
        project,
        _record(
            MISSING_TITLE_ID,
            "alpha:task",
            "missing-title",
            {},
            lifecycle_state="planned",
        ),
    )
    _plant(
        project,
        _record(
            BAD_STATE_ID,
            "alpha:task",
            "bad-state",
            {"title": "Titled"},
            lifecycle_state="nope",
        ),
    )
    assert project.validate() == [
        f"{MISSING_TITLE_ID}: missing payload field 'title'",
        f"{BAD_STATE_ID}: invalid lifecycle state 'nope'",
    ]
