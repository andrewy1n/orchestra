"""Retired record types stay readable and cannot be written."""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass
from pathlib import Path

import pytest
from conftest import ALPHA, Cli, CliResult, Site

from orchestra.canon.project import Project, open_store
from orchestra.canon.schema import SchemaError, SchemaSet, validate_module
from orchestra.canon.types import JsonObject, JsonValue, OperationResult, Record
from orchestra.canon.validation import (
    ValidationError,
    record_errors,
    reject_retired_type,
    validate_record,
    validate_store,
)


def _types() -> JsonObject:
    return {
        "config": {
            "purpose": "Settings for one component",
            "lifecycle": "current",
            "fields": {"title": {"type": "string"}},
        },
        "note": {
            "purpose": "What happened",
            "lifecycle": "event",
            "fields": {"message": {"type": "string"}},
        },
        "task": {
            "purpose": "A unit of work",
            "lifecycle": "staged",
            "fields": {"title": {"type": "string"}},
        },
    }


def _module() -> JsonObject:
    return {
        "namespace": "alpha",
        "version": "0.1.0",
        "types": _types(),
        "migrations": [],
    }


def _note(record_type: str = "alpha:note") -> Record:
    payload: JsonObject = {"message": "hi"}
    relationships: dict[str, list[str]] = {}
    return {
        "id": "rec-1",
        "record_type": record_type,
        "subject": "e1",
        "lifecycle_state": "recorded",
        "payload": payload,
        "relationships": relationships,
        "recorded_at": "2020-01-01T00:00:00Z",
        "revision": "1",
    }


def _schemas(*retired: str) -> SchemaSet:
    module = _module()
    module["retired_types"] = list(retired)
    return SchemaSet({"alpha": validate_module(module, "module")})


def test_validate_module_accepts_retired_types() -> None:
    omitted = validate_module(_module(), "module")
    assert "retired_types" not in omitted

    empty = _module()
    empty["retired_types"] = []
    assert validate_module(empty, "module")["retired_types"] == []

    listed = _module()
    listed["retired_types"] = ["config", "note"]
    accepted = validate_module(listed, "module")
    assert accepted["retired_types"] == ["config", "note"]
    schemas = SchemaSet({"alpha": accepted})
    assert schemas.is_retired("alpha:config")
    assert schemas.is_retired("alpha:note")
    assert schemas.get("alpha:config").retired is True
    assert schemas.get("alpha:config").fields["title"] == {"type": "string"}
    assert not schemas.is_retired("alpha:task")
    assert schemas.get("alpha:task").retired is False


@pytest.mark.parametrize(
    ("retired_types", "fragment"),
    [
        ("config", "must be a list"),
        (None, "must be a list"),
        ({"config": True}, "must be a list"),
        (["config", 1], "must be a string"),
        (["config", ""], "non-empty"),
        (["config", "config"], "listed more than once"),
        (["Config"], "lowercase slug"),
        (["not a slug"], "lowercase slug"),
        (["missing"], "not declared in types"),
    ],
)
def test_validate_module_rejects_retired_types(retired_types: JsonValue, fragment: str) -> None:
    module = _module()
    module["retired_types"] = retired_types
    with pytest.raises(SchemaError, match=fragment):
        validate_module(module, "module")


def test_validate_store_accepts_historical_retired_records() -> None:
    schemas = _schemas("note")
    record = _note()
    assert validate_store(schemas, [record]) == []
    assert record_errors(schemas, record, None, allow_retired=True) == []
    assert record_errors(schemas, record, None, allow_retired=False) == [
        "rec-1: record type 'alpha:note' is retired"
    ]
    with pytest.raises(ValidationError, match="is retired") as raised:
        validate_record(schemas, record)
    assert raised.value.code == "validation"


def test_reject_retired_type_names_the_record_type() -> None:
    schemas = _schemas("note")
    with pytest.raises(ValidationError, match="record type 'alpha:note' is retired") as raised:
        reject_retired_type(schemas.get("alpha:note"))
    assert raised.value.code == "retired_type"
    reject_retired_type(schemas.get("alpha:task"))


def _record_id(result: object) -> str:
    if not isinstance(result, dict):
        raise AssertionError(result)
    record = result.get("record")
    if not isinstance(record, dict):
        raise AssertionError(result)
    record_id = record.get("id")
    if not isinstance(record_id, str):
        raise AssertionError(result)
    return record_id


def _mapping(value: object) -> dict[object, object]:
    if not isinstance(value, dict):
        raise AssertionError(value)
    return value


def _apply_failure(result: OperationResult) -> tuple[str, str]:
    raw: object = result
    if not isinstance(raw, dict):
        raise AssertionError(result)
    error = raw.get("error")
    message = raw.get("message")
    if result["ok"] or not isinstance(error, str) or not isinstance(message, str):
        raise AssertionError(result)
    return error, message


@dataclass(frozen=True)
class RetiredStore:
    cli: Cli
    repo: Path
    config_id: str
    log_id: str
    task_id: str

    def project(self) -> Project:
        return open_store(self.repo)


@pytest.fixture
def retired(cli: Cli, site: Site, repo: Path) -> RetiredStore:
    cli.ok("init", "--schemas", "alpha")
    task = cli.ok("create", "--type", "alpha:task", "--subject", "t", "--set", 'title="do it"')
    config = cli.ok(
        "create",
        "--type",
        "alpha:config",
        "--subject",
        "settings",
        "--set",
        'title="main"',
        "--set",
        "level=1",
    )
    log = cli.ok(
        "create",
        "--type",
        "alpha:log",
        "--subject",
        "entry",
        "--set",
        "task=t",
        "--set",
        'message="started"',
    )
    bumped = copy.deepcopy(ALPHA)
    bumped["version"] = "0.2.0"
    bumped["retired_types"] = ["config", "log"]
    site.publish(bumped)
    synced = _mapping(cli.ok("schemas", "sync"))
    assert synced["errors"] == []
    assert synced["schemas"] == {
        "alpha": {"from": "0.1.0", "to": "0.2.0", "action": "updated"},
    }
    return RetiredStore(cli, repo, _record_id(config), _record_id(log), _record_id(task))


def _assert_retired_cli(result: CliResult, record_type: str) -> None:
    body = _mapping(result.json)
    assert result.code == 4
    assert body["error"] == "retired_type"
    assert body["message"] == f"record type {record_type!r} is retired"


def test_historical_records_stay_valid_after_retirement(retired: RetiredStore) -> None:
    snapshot = json.loads((retired.repo / ".canon" / "schemas" / "alpha.json").read_text())
    assert isinstance(snapshot, dict)
    assert snapshot["version"] == "0.2.0"
    assert snapshot["retired_types"] == ["config", "log"]
    assert "config" in snapshot["types"]
    assert "log" in snapshot["types"]

    got = _mapping(retired.cli.ok("get", "--id", retired.config_id))
    assert got["record_type"] == "alpha:config"
    assert _mapping(got["payload"])["title"] == "main"
    listed = _mapping(retired.cli.ok("list", "--type", "alpha:config"))
    assert listed["count"] == 1
    records = listed["records"]
    assert isinstance(records, list)
    assert _mapping(records[0])["id"] == retired.config_id
    assert _mapping(retired.cli.ok("validate"))["status"] == "valid"

    project = retired.project()
    assert project.validate() == []
    assert project.get(retired.config_id)["subject"] == "settings"
    assert project.get(retired.log_id)["lifecycle_state"] == "recorded"
    listed_configs = project.list("alpha:config")
    assert [record["id"] for record in listed_configs] == [retired.config_id]
    found = project.find("alpha:config", "settings")
    assert found is not None and found["id"] == retired.config_id
    assert project.resolve("alpha:log", "entry")["id"] == retired.log_id
    stored_ids = {record["id"] for record in project.records()}
    assert {retired.config_id, retired.log_id, retired.task_id} <= stored_ids
    assert project.history(retired.config_id)[-1]["lifecycle_state"] == "active"
    assert project.history(retired.log_id)[-1]["lifecycle_state"] == "recorded"
    assert project.schemas().is_retired("alpha:config")
    assert project.schemas().is_retired("alpha:log")
    assert not project.schemas().is_retired("alpha:task")


def test_mutations_reject_retired_types(retired: RetiredStore) -> None:
    cli = retired.cli
    _assert_retired_cli(
        cli(
            "create",
            "--type",
            "alpha:config",
            "--subject",
            "other",
            "--set",
            'title="n"',
            "--set",
            "level=2",
        ),
        "alpha:config",
    )
    _assert_retired_cli(
        cli("update", "--id", retired.config_id, "--set", 'title="changed"'),
        "alpha:config",
    )
    _assert_retired_cli(
        cli(
            "supersede",
            "--id",
            retired.config_id,
            "--set",
            'title="next"',
            "--set",
            "level=2",
        ),
        "alpha:config",
    )
    _assert_retired_cli(
        cli("correct", "--id", retired.log_id, "--set", 'message="fixed"'),
        "alpha:log",
    )

    project = retired.project()
    config_payload: JsonObject = {"title": "n", "level": 2}
    with pytest.raises(ValidationError, match="is retired") as created:
        project.create(
            record_type="alpha:config",
            subject="other",
            payload=config_payload,
        )
    assert created.value.code == "retired_type"
    with pytest.raises(ValidationError, match="is retired") as updated:
        project.update(retired.config_id, payload={"title": "changed"})
    assert updated.value.code == "retired_type"
    with pytest.raises(ValidationError, match="is retired") as superseded:
        project.supersede(retired.config_id, payload=config_payload)
    assert superseded.value.code == "retired_type"
    with pytest.raises(ValidationError, match="is retired") as corrected:
        project.correct(retired.log_id, payload={"message": "fixed"})
    assert corrected.value.code == "retired_type"

    apply_payload: JsonObject = {"title": "n", "level": 9}
    apply_op: JsonObject = {
        "op": "create",
        "type": "alpha:config",
        "subject": "via-api",
        "payload": apply_payload,
    }
    applied = project.apply([apply_op])
    error, message = _apply_failure(applied[0])
    assert error == "validation"
    assert "is retired" in message

    ndjson = "\n".join(
        [
            json.dumps(
                {
                    "op": "create",
                    "type": "alpha:config",
                    "subject": "via-apply",
                    "payload": {"title": "n", "level": 9},
                }
            ),
            json.dumps(
                {
                    "op": "create",
                    "type": "alpha:task",
                    "subject": "via-apply",
                    "payload": {"title": "still"},
                }
            ),
        ]
    )
    result = cli("apply", stdin=ndjson + "\n")
    assert result.code == 1
    body = _mapping(result.json)
    assert body["ok"] is False
    results = body["results"]
    assert isinstance(results, list)
    failed = _mapping(results[0])
    assert failed["ok"] is False
    assert failed["error"] == "validation"
    assert "is retired" in str(failed["message"])
    assert _mapping(results[1])["ok"] is True

    kept = project.get(retired.config_id)
    assert kept["payload"]["title"] == "main"
    assert project.get(retired.log_id)["payload"]["message"] == "started"
    assert project.validate() == []

    created_task = _mapping(
        cli.ok("create", "--type", "alpha:task", "--subject", "still", "--set", 'title="ok"')
    )
    task_id = _record_id(created_task)
    moved = _mapping(cli.ok("update", "--id", task_id, "--transition", "in_progress"))
    assert _mapping(moved["record"])["lifecycle_state"] == "in_progress"
    fresh: JsonObject = {"title": "alive"}
    written = project.create(record_type="alpha:task", subject="alive", payload=fresh)
    assert written["record_type"] == "alpha:task"
    assert not project.schemas().is_retired("alpha:task")


def test_schemas_show_marks_only_retired_types(retired: RetiredStore) -> None:
    config = _mapping(retired.cli.ok("schemas", "show", "--type", "alpha:config"))
    assert config["record_type"] == "alpha:config"
    assert config["retired"] is True
    log = _mapping(retired.cli.ok("schemas", "show", "--type", "log"))
    assert log["record_type"] == "alpha:log"
    assert log["retired"] is True
    task = _mapping(retired.cli.ok("schemas", "show", "--type", "alpha:task"))
    assert "retired" not in task
    assert task["record_type"] == "alpha:task"

    overview = _mapping(_mapping(retired.cli.ok("schemas", "show"))["schemas"])
    alpha = _mapping(_mapping(overview["alpha"])["types"])
    assert _mapping(alpha["config"])["retired"] is True
    assert _mapping(alpha["log"])["retired"] is True
    assert alpha["task"] == {"purpose": "A unit of work", "lifecycle": "staged"}
    assert "retired" not in _mapping(alpha["task"])
    assert "retired" not in _mapping(alpha["issue"])
