from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from conftest import git

from orchestra.canon import field_values, fields, payload_view, record_payload
from orchestra.canon.backend import open_backend
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.project import Project
from orchestra.canon.revision import with_revision
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.conductor.landing import repair_round
from orchestra.conductor.verification.review import repair_brief
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.views import render
from tests.interfaces.interfaces_support import Result, invoke

WORK_ITEM = "score:work-item"
ACCEPTANCE = "score:acceptance"
CHECK_RUN = "tuner:check-run"
OWNED_TYPES = (WORK_ITEM, ACCEPTANCE, CHECK_RUN)
EFFORT = "alpha"
PHASE = "p1"
TASK = "api"
DEPENDENCY = "base"
SUITE = f"{PHASE}:unit"
CONTRACT = "**R1:** Reject unsigned calls."
COMPONENT = "Own the payments gateway."
FAILURE_BODY = "assertion failed in the gateway"
BODY = "## Description\n\nR1: Reject unsigned calls.\n\n## Approach\n\nGuard the entry."

TASK_SCOPE = f"""## Task Scope

**title**: Gateway
**phase**: {PHASE}
**effort**: {EFFORT}
**state**: planned
**requirements**: R1
**touches**: payments/gateway.py
**depends_on**: {DEPENDENCY}

### Description

R1: Reject unsigned calls.

### Approach

Guard the entry.
"""


@dataclass(frozen=True)
class World:
    project: Project
    task: Record
    run: Record

    @property
    def root(self) -> Path:
        return self.project.project_root


def _task_payload() -> JsonObject:
    return {
        "title": "Gateway",
        "assignee": "",
        "effort": EFFORT,
        "phase": PHASE,
        "kind": "deliver",
        "executor": "inline",
        "size": "S",
        "estimate_minutes": 5,
        "requirements": ["R1"],
        "touches": ["payments/gateway.py"],
        "depends_on": [DEPENDENCY],
    }


def _run_payload(result: str) -> JsonObject:
    return {
        "phase": PHASE,
        "criterion_id": SUITE,
        "revision": "rev-1",
        "result": result,
        "effort": EFFORT,
        "method": "check",
        "signed_by": "",
    }


@pytest.fixture
def world(tmp_path: Path) -> World:
    project = make_project(tmp_path / "repo")
    seed_effort(project, EFFORT, PHASE)
    phase = project.list("score:phase")[0]
    project.update(
        phase["id"],
        record_type="score:phase",
        transition="in_progress",
        body=f"{phase.get('body') or ''}\n\n## Landing\n",
    )
    git(project.project_root, "branch", f"phase/{PHASE}")
    create(
        project,
        "composer:component",
        "gateway",
        {"area": "payments", "module_prefixes": ["payments"]},
        f"## Responsibility\n{COMPONENT}\n",
    )
    create(
        project,
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "api-data",
            "requirements": ["R1"],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(CONTRACT),
        },
        f"## Contract\n\n{CONTRACT}\n\n## Implementation Plan\n\nAdd the guard.\n",
    )
    dependency = create(
        project,
        WORK_ITEM,
        DEPENDENCY,
        {"title": "Base", "assignee": "", "effort": EFFORT, "phase": PHASE, "kind": "deliver"},
        BODY,
    )
    for state in ("in_progress", "done"):
        project.update(dependency["id"], record_type=WORK_ITEM, transition=state)
    task = create(project, WORK_ITEM, TASK, _task_payload(), BODY)
    run = create(project, CHECK_RUN, SUITE, _run_payload("fail"), FAILURE_BODY)
    return World(project, task, run)


def _rewrite(world: World, record: Record, payload: JsonObject) -> None:
    current = world.project.get(record["id"], record_type=record["record_type"])
    changed = Record(**current)
    changed.pop("derived", None)
    changed["payload"] = payload
    open_backend(world.project.store_path).write_record(
        with_revision(changed), expected_revision=current["revision"]
    )


def _insert(
    world: World,
    like: Record,
    payload: JsonObject,
    *,
    subject: str | None = None,
    state: str | None = None,
    corrects: str | None = None,
) -> Record:
    backend = open_backend(world.project.store_path)
    record = Record(**like)
    record.pop("derived", None)
    record["id"] = backend.new_id()
    record["payload"] = payload
    record["subject"] = subject or like["subject"]
    record["lifecycle_state"] = state or like["lifecycle_state"]
    record["relationships"] = {"corrects": [corrects]} if corrects else {}
    return backend.create_record(with_revision(record))


def _changed(payload: JsonObject, field: str, value: JsonValue, missing: bool) -> JsonObject:
    if missing:
        return {key: item for key, item in payload.items() if key != field}
    return {**payload, field: value}


def _brief(world: World) -> Result:
    return invoke("orchestra", ["brief", TASK], world.root)


def _wave(world: World) -> Result:
    return invoke("orchestra", ["wave", "start", PHASE], world.root)


def _repair(world: World) -> Result:
    return invoke("orchestra", ["repair-brief", "--phase", PHASE], world.root)


def _section(text: str, heading: str) -> str:
    return heading + text.split(heading, 1)[1].split("\n## ", 1)[0]


def _assert_names(result: Result, record_id: str, field: str) -> None:
    assert result.code != 0, result.out
    assert f"record {record_id}: field {field}:" in result.out + result.err, result.err
    assert "Traceback" not in result.err


@pytest.fixture
def generic_reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    helpers = (field_values, fields, payload_view)
    helper_files = {module.__file__ for module in helpers}
    consumer_files = {render.__file__, repair_brief.__file__, repair_round.__file__}

    def spy(record: Record | JsonObject) -> JsonObject:
        frame = inspect.currentframe()
        while frame is not None and (
            frame.f_code is spy.__code__ or frame.f_code.co_filename in helper_files
        ):
            frame = frame.f_back
        record_type = record.get("record_type")
        if (
            frame is not None
            and frame.f_code.co_filename in consumer_files
            and record_type in OWNED_TYPES
        ):
            seen.append(f"{frame.f_code.co_name} reads {record_type}")
        return record_payload(record)

    for module in helpers:
        monkeypatch.setattr(module, "record_payload", spy)
    return seen


@pytest.mark.parametrize("command", [_brief, _wave], ids=["brief", "wave-start"])
def test_blueprint_brief_reads_the_work_item_only_through_its_owner(
    world: World, generic_reads: list[str], command: Callable[[World], Result]
) -> None:
    result = command(world)
    assert result.code == 0, result.err
    assert sorted(set(generic_reads)) == []


def test_repair_brief_reads_the_check_run_only_through_its_owner(
    world: World, generic_reads: list[str]
) -> None:
    result = _repair(world)
    assert result.code == 0, result.err
    assert sorted(set(generic_reads)) == []


def test_brief_output_for_a_valid_work_item_is_unchanged(world: World) -> None:
    result = _brief(world)
    assert result.code == 0, result.err
    assert _section(result.out, "## Task Scope") == TASK_SCOPE
    assert COMPONENT in _section(result.out, "## Architecture Context")


def test_brief_omits_absent_optional_work_item_fields(world: World) -> None:
    payload = {k: v for k, v in _task_payload().items() if k not in ("touches", "depends_on")}
    _rewrite(world, world.task, payload)
    result = _brief(world)
    assert result.code == 0, result.err
    scope = _section(result.out, "## Task Scope")
    assert "**touches**" not in scope
    assert "**depends_on**" not in scope
    assert "## Architecture Context" not in result.out


BAD_WORK_ITEM = (
    ("title", None, True),
    ("assignee", None, True),
    ("effort", None, True),
    ("title", 5, False),
    ("touches", "payments", False),
    ("depends_on", DEPENDENCY, False),
)


@pytest.mark.parametrize(("field", "value", "missing"), BAD_WORK_ITEM)
def test_brief_fails_on_a_bad_live_work_item(
    world: World, field: str, value: JsonValue, missing: bool
) -> None:
    _rewrite(world, world.task, _changed(_task_payload(), field, value, missing))
    _assert_names(_brief(world), world.task["id"], field)


@pytest.mark.parametrize(("field", "value", "missing"), [BAD_WORK_ITEM[0], BAD_WORK_ITEM[4]])
def test_wave_start_fails_on_a_bad_live_work_item(
    world: World, field: str, value: JsonValue, missing: bool
) -> None:
    _rewrite(world, world.task, _changed(_task_payload(), field, value, missing))
    _assert_names(_wave(world), world.task["id"], field)


@pytest.mark.parametrize(("field", "value", "missing"), BAD_WORK_ITEM)
def test_brief_leaves_out_a_bad_replaced_work_item(
    world: World, field: str, value: JsonValue, missing: bool
) -> None:
    intact = _brief(world)
    _insert(world, world.task, _changed(_task_payload(), field, value, missing), state="superseded")
    result = _brief(world)
    assert result.code == 0, result.err
    assert result.out == intact.out


def test_wave_start_leaves_out_a_bad_replaced_work_item(world: World) -> None:
    _insert(world, world.task, _changed(_task_payload(), "touches", 5, False), state="superseded")
    result = _wave(world)
    assert result.code == 0, result.err


def test_repair_brief_output_for_valid_check_runs_is_unchanged(world: World) -> None:
    _insert(world, world.run, _run_payload("pass"), subject=f"{PHASE}:types")
    _insert(world, world.run, _run_payload("fail"), subject="elsewhere")
    result = _repair(world)
    assert result.code == 0, result.err
    assert _section(result.out, "## Failures & Blocking Findings") == (
        "## Failures & Blocking Findings\n\n"
        f"- **subject**: `{SUITE}`\n"
        "  - **revision**: `rev-1`\n"
        "  - **result**: `fail`\n\n"
        f"{FAILURE_BODY}\n"
    )


def _failures(world: World) -> list[str]:
    from orchestra.config.project_config import load_project_config

    found = repair_round.collect_store_failures(
        world.project.records(),
        PHASE,
        head="rev-1",
        config=load_project_config(world.root),
    )
    return [failure.fingerprint for failure in found]


def test_repair_round_reads_the_check_run_only_through_its_owner(
    world: World, generic_reads: list[str]
) -> None:
    assert _failures(world) == [f"check:{SUITE}"]
    assert sorted(set(generic_reads)) == []


@pytest.mark.parametrize(
    ("field", "value", "missing"),
    [("result", None, True), ("result", "maybe", False), ("revision", 5, False)],
    ids=["missing", "unknown-value", "wrong-type"],
)
def test_repair_round_fails_on_a_bad_live_check_run(
    world: World, field: str, value: JsonValue, missing: bool
) -> None:
    bad = _insert(world, world.run, _changed(_run_payload("fail"), field, value, missing))
    with pytest.raises(RecordShapeError, match=rf"record {bad['id']}: field {field}:"):
        _failures(world)


def test_repair_round_leaves_out_a_bad_corrected_check_run(world: World) -> None:
    bad = _insert(world, world.run, _changed(_run_payload("fail"), "result", None, True))
    _insert(world, world.run, _run_payload("pass"), corrects=bad["id"])
    assert _failures(world) == [f"check:{SUITE}"]


@pytest.mark.parametrize("subject", [PHASE, SUITE])
@pytest.mark.parametrize(
    ("value", "missing"),
    [(None, True), (5, False), ("maybe", False)],
    ids=["missing", "wrong-type", "unknown-value"],
)
def test_repair_brief_fails_on_a_live_check_run_with_a_bad_result(
    world: World, subject: str, value: JsonValue, missing: bool
) -> None:
    payload = _changed(_run_payload("fail"), "result", value, missing)
    bad = _insert(world, world.run, payload, subject=subject)
    _assert_names(_repair(world), bad["id"], "result")


@pytest.mark.parametrize("result", ["fail", "pass"])
@pytest.mark.parametrize("field", ["criterion_id", "revision", "effort", "method", "signed_by"])
def test_repair_brief_fails_on_a_live_check_run_without_a_required_field(
    world: World, result: str, field: str
) -> None:
    bad = _insert(world, world.run, _changed(_run_payload(result), field, None, True))
    _assert_names(_repair(world), bad["id"], field)


@pytest.mark.parametrize(
    ("value", "missing"), [(None, True), (5, False)], ids=["missing", "wrong-type"]
)
def test_repair_brief_leaves_out_a_bad_corrected_check_run(
    world: World, value: JsonValue, missing: bool
) -> None:
    intact = _repair(world)
    bad = _insert(world, world.run, _changed(_run_payload("fail"), "result", value, missing))
    _insert(world, world.run, _run_payload("pass"), corrects=bad["id"])
    result = _repair(world)
    assert result.code == 0, result.err
    assert result.out == intact.out
