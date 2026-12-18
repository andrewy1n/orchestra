from __future__ import annotations

import copy
from collections.abc import Mapping
from pathlib import Path

import pytest
from conftest import ALPHA, Cli, Site, make_task

from orchestra.canon.project import Project, open_store
from orchestra.canon.schema import SchemaError, validate_module
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.validation import ValidationError


@pytest.fixture
def allow_empty_project(cli: Cli, site: Site, repo: Path) -> Project:
    module = copy.deepcopy(ALPHA)
    module["types"]["log"]["fields"]["task"] = {"ref": "alpha:task", "allow_empty": True}
    site.publish(module)
    cli.ok("init", "--schemas", "alpha,beta")
    return open_store(repo)


def _log(project: Project, task: str | None) -> Record:
    payload: JsonObject = {"message": "m"} if task is None else {"task": task, "message": "m"}
    return project.create(record_type="alpha:log", subject="l", payload=payload)


def test_allow_empty_ref_refuses_a_missing_key(allow_empty_project: Project) -> None:
    with pytest.raises(ValidationError, match="missing payload field 'task'"):
        _log(allow_empty_project, None)


def test_allow_empty_ref_accepts_an_empty_string(allow_empty_project: Project) -> None:
    assert _log(allow_empty_project, "")["payload"]["task"] == ""


def test_allow_empty_ref_refuses_an_unknown_subject(allow_empty_project: Project) -> None:
    with pytest.raises(ValidationError, match="no alpha:task record with subject 'ghost'"):
        _log(allow_empty_project, "ghost")


def test_allow_empty_ref_accepts_a_known_subject(allow_empty_project: Project) -> None:
    make_task(allow_empty_project, "t")
    assert _log(allow_empty_project, "t")["payload"]["task"] == "t"


def _module(field: Mapping[str, object]) -> dict:
    return {
        "namespace": "test",
        "version": "1.0.0",
        "types": {
            "plan": {
                "purpose": "Plan",
                "lifecycle": "staged",
                "fields": {"target": field},
            }
        },
    }


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ({"ref": "test:plan", "allow_empty": True, "optional": True}, "cannot be combined"),
        ({"ref": "test:plan", "allow_empty": True, "optional": False}, "cannot be combined"),
        ({"type": "string", "allow_empty": True}, "unknown keys"),
        ({"list": {"ref": "test:plan", "allow_empty": True}}, "unknown keys"),
        (
            {"ref": "test:plan", "allow_empty": True, "optional_when_superseded": True},
            "cannot be combined",
        ),
        ({"ref": "test:plan", "allow_empty": "yes"}, "must be a boolean"),
    ],
)
def test_parser_refuses_misplaced_allow_empty(field: dict, message: str) -> None:
    with pytest.raises(SchemaError, match=message):
        validate_module(_module(field))


def test_parser_accepts_a_required_allow_empty_ref() -> None:
    validate_module(_module({"ref": "test:plan", "allow_empty": True}))


@pytest.mark.parametrize(
    "extra",
    [{"optional": True}, {"optional_when_superseded": True}, {"optional_when_superseded": False}],
)
def test_parser_accepts_allow_empty_on_an_enum_with_any_omission_rule(extra: dict) -> None:
    validate_module(_module({"enum": ["a"], "allow_empty": True, **extra}))


@pytest.fixture
def blank_owner_project(cli: Cli, site: Site, repo: Path) -> Project:
    module = copy.deepcopy(ALPHA)
    module["types"]["task"]["fields"]["owner"] = {
        "enum": ["ann", "bob"],
        "optional": True,
        "allow_empty": True,
    }
    site.publish(module)
    cli.ok("init", "--schemas", "alpha,beta")
    return open_store(repo)


def _task_with_owner(project: Project, owner: str) -> Record:
    return project.create(
        record_type="alpha:task", subject="t", payload={"title": "t", "owner": owner}
    )


def test_optional_enum_refuses_a_blank_without_allow_empty(project: Project) -> None:
    with pytest.raises(ValidationError, match="'owner'"):
        _task_with_owner(project, "")


def test_optional_enum_accepts_a_blank_with_allow_empty(blank_owner_project: Project) -> None:
    assert _task_with_owner(blank_owner_project, "")["payload"]["owner"] == ""


def test_sync_refuses_changed_text_with_the_same_version(cli: Cli, site: Site) -> None:
    cli.ok("init", "--schemas", "alpha")
    changed = copy.deepcopy(ALPHA)
    changed["types"]["task"]["fields"]["estimate"] = {"type": "integer", "optional": True}
    site.publish(changed)
    result = cli("schemas", "sync")
    assert result.code == 4
    assert "alpha" in result.json["message"]
    assert "bump" in result.json["message"]


def test_sync_accepts_changed_text_with_a_bumped_version(cli: Cli, site: Site) -> None:
    cli.ok("init", "--schemas", "alpha")
    changed = copy.deepcopy(ALPHA)
    changed["version"] = "0.1.1"
    changed["types"]["task"]["fields"]["estimate"] = {"type": "integer", "optional": True}
    site.publish(changed)
    synced = cli.ok("schemas", "sync")
    assert synced is not None
    assert synced["schemas"]["alpha"]["action"] == "updated"
