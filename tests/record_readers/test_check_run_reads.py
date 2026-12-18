from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from record_readers.plant import plant

from orchestra.canon.backend import open_backend
from orchestra.canon.project import Project
from orchestra.canon.revision import with_revision
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.tuner.evidence.records import read_check_run
from orchestra.views.read.task import load_task_detail

CHECK_RUN = "tuner:check-run"
EFFORT = "alpha"
PHASE = "p1"
TASK = "t1"
NO_TYPED_ATTRIBUTE = "<no typed attribute>"
SPEC_BODY = (
    "## Requirements\n\nR1: One.\n\n## Acceptance criteria\n\nR1 holds.\n\n## Constraints\n\nNone.\n\n"
    "## Non-goals\n\nNone.\n\n## Invariants\n\nNone.\n\n## Assumptions\n\nNone."
)

REQUIRED_WRONG: tuple[tuple[str, JsonValue], ...] = (
    ("criterion_id", 5),
    ("revision", 5),
    ("result", "maybe"),
    ("effort", 5),
    ("method", 5),
    ("signed_by", 5),
)
OPTIONAL_WRONG: tuple[tuple[str, JsonValue], ...] = (
    ("requirement", 5),
    ("evidence_kind", 5),
    ("exit_code", "1"),
    ("duration_s", "1"),
    ("output_sha256", 5),
    ("runner", 5),
    ("diff_sha256", 5),
    ("failing_node_ids", "t::a"),
    ("signed_note", 5),
    ("informed_by", "acceptance"),
    ("trigger", 5),
    ("levels", "land"),
    ("check", 5),
    ("timed_out", "yes"),
    ("execution_digest", 5),
    ("scope_digest", 5),
    ("signature", 5),
    ("reused_from", 5),
    ("skip_reason", 5),
)
LIST_FIELDS = frozenset({"failing_node_ids", "informed_by", "levels"})

COMMANDS: tuple[tuple[str, ...], ...] = (
    ("handoff",),
    ("view", "status"),
    ("view", "verification"),
    ("gate", PHASE),
    ("metrics", "phases"),
    ("store", "scan"),
)
REVIEW_BRIEF = ("review-brief", "--phase", PHASE, "--base", "HEAD")


@dataclass(frozen=True)
class Store:
    project: Project
    acceptance: Record
    run: Record

    @property
    def root(self) -> Path:
        return self.project.project_root


@pytest.fixture
def store(tmp_path: Path) -> Store:
    project = make_project(tmp_path / "repo")
    seed_effort(project, EFFORT, PHASE)
    phase = project.list("score:phase")[0]
    project.update(
        phase["id"],
        record_type="score:phase",
        transition="in_progress",
        body=f"{phase.get('body') or ''}\n\n## Landing\n",
    )
    done = create(project, "score:phase", "p0", {"title": "Done", "ordinal": 0, "effort": EFFORT})
    project.update(done["id"], record_type="score:phase", transition="in_progress")
    project.update(done["id"], record_type="score:phase", transition="done")
    plant(
        project,
        "score:specification",
        PHASE,
        {"weight": "full", "phase": PHASE, "effort": EFFORT, "requirements": ["R1"]},
        SPEC_BODY,
    )
    create(
        project,
        "score:work-item",
        TASK,
        {
            "title": "Task",
            "phase": PHASE,
            "kind": "deliver",
            "assignee": "",
            "effort": EFFORT,
            "requirements": ["R1"],
        },
        "## Description\n\nR1: One.\n\n## Approach\n\nDo.",
    )
    acceptance = plant(
        project,
        "score:acceptance",
        TASK,
        {
            "requirement": "R1",
            "method": "check",
            "phase": PHASE,
            "effort": EFFORT,
            "verify_command": "true",
        },
    )
    run = create(project, CHECK_RUN, TASK, _required(acceptance["id"]))
    return Store(project, acceptance, run)


def _required(criterion: str) -> JsonObject:
    return {
        "phase": PHASE,
        "criterion_id": criterion,
        "revision": "abc123",
        "result": "pass",
        "effort": EFFORT,
        "method": "check",
        "signed_by": "",
    }


def _every_field(criterion: str) -> JsonObject:
    return {
        **_required(criterion),
        "requirement": "R1",
        "evidence_kind": "unit",
        "exit_code": 0,
        "duration_s": 1.5,
        "output_sha256": "sha256:output",
        "runner": "orchestra",
        "diff_sha256": "sha256:diff",
        "failing_node_ids": ["t::a"],
        "signed_note": "note",
        "informed_by": [criterion],
        "trigger": "land",
        "levels": ["land"],
        "check": "unit",
        "timed_out": False,
        "execution_digest": "sha256:execution",
        "scope_digest": "sha256:scope",
        "signature": "signature",
        "reused_from": "rec-original",
        "skip_reason": "reason",
    }


def _store_unvalidated(store: Store, payload: JsonObject) -> Record:
    backend = open_backend(store.project.store_path)
    record = Record(**store.run)
    record["id"] = backend.new_id()
    record["payload"] = payload
    return backend.create_record(with_revision(record))


def _without(store: Store, field: str) -> Record:
    payload = {k: v for k, v in _required(store.acceptance["id"]).items() if k != field}
    return _store_unvalidated(store, payload)


def _with_wrong(store: Store, field: str, value: JsonValue) -> Record:
    return _store_unvalidated(store, {**_required(store.acceptance["id"]), field: value})


def _run(store: Store, module: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", module, *args], cwd=store.root, capture_output=True, text=True
    )


def _orchestra(store: Store, *args: str) -> subprocess.CompletedProcess[str]:
    return _run(store, "orchestra.cli", *args)


def _output(result: subprocess.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


def _assert_fails_cleanly(result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode != 0, _output(result)
    assert "Traceback" not in result.stderr, result.stderr


def _assert_names_record(result: subprocess.CompletedProcess[str], bad: Record) -> None:
    _assert_fails_cleanly(result)
    assert bad["id"] in _output(result), _output(result)


def _assert_names_field(result: subprocess.CompletedProcess[str], field: str) -> None:
    _assert_fails_cleanly(result)
    output = _output(result)
    assert f"field {field}:" in output or f" {field}: " in output, output


@pytest.mark.parametrize("field", [name for name, _ in REQUIRED_WRONG])
def test_missing_field_in_handoff_names_record(store: Store, field: str) -> None:
    bad = _without(store, field)

    _assert_names_record(_orchestra(store, "handoff"), bad)


@pytest.mark.parametrize("field", [name for name, _ in REQUIRED_WRONG])
def test_missing_field_in_handoff_names_field(store: Store, field: str) -> None:
    _without(store, field)

    _assert_names_field(_orchestra(store, "handoff"), field)


@pytest.mark.parametrize(("field", "value"), [*REQUIRED_WRONG, *OPTIONAL_WRONG])
def test_wrong_type_in_handoff_names_record_and_names_field(
    store: Store, field: str, value: JsonValue
) -> None:
    bad = _with_wrong(store, field, value)

    result = _orchestra(store, "handoff")

    _assert_names_record(result, bad)
    _assert_names_field(result, field)


@pytest.mark.parametrize("command", COMMANDS, ids=" ".join)
def test_missing_field_fails_each_command_and_names_record_and_field(
    store: Store, command: tuple[str, ...]
) -> None:
    bad = _without(store, "effort")

    result = _orchestra(store, *command)

    _assert_names_record(result, bad)
    _assert_names_field(result, "effort")


@pytest.mark.parametrize("command", COMMANDS, ids=" ".join)
def test_wrong_type_fails_each_command_and_names_record_and_field(
    store: Store, command: tuple[str, ...]
) -> None:
    bad = _with_wrong(store, "runner", 5)

    result = _orchestra(store, *command)

    _assert_names_record(result, bad)
    _assert_names_field(result, "runner")


def test_status_ignores_check_runs_outside_its_read_scope(store: Store) -> None:
    before = _orchestra(store, "status")
    assert before.returncode == 0, before.stderr

    _with_wrong(store, "runner", 5)
    after = _orchestra(store, "status")
    assert after.returncode == 0, after.stderr
    assert after.stdout == before.stdout


@pytest.mark.parametrize(
    ("field", "value", "missing"),
    [("effort", None, True), ("runner", 5, False)],
    ids=["missing", "wrong-type"],
)
def test_review_brief_fails_on_a_bad_review_check_run_and_names_record_and_field(
    store: Store, field: str, value: JsonValue, missing: bool
) -> None:
    payload = _required(store.acceptance["id"])
    if missing:
        del payload[field]
    else:
        payload[field] = value
    record = Record(**store.run)
    record["subject"] = f"{PHASE}-review"
    bad = _store_unvalidated(replace(store, run=record), payload)

    result = _orchestra(store, *REVIEW_BRIEF)

    _assert_names_record(result, bad)
    _assert_names_field(result, field)


@pytest.mark.parametrize("field", [name for name, _ in OPTIONAL_WRONG])
def test_absent_optional_field_has_one_typed_result(store: Store, field: str) -> None:
    payload = _every_field(store.acceptance["id"])
    del payload[field]
    record = create(store.project, CHECK_RUN, TASK, payload)

    run = read_check_run(record, 1)

    expected = () if field in LIST_FIELDS else None
    assert getattr(run, field, NO_TYPED_ATTRIBUTE) == expected
    for command in (("handoff",), ("store", "scan")):
        result = _orchestra(store, *command)
        assert result.returncode == 0, _output(result)


def test_check_name_is_the_check_or_the_subject_when_check_is_absent(store: Store) -> None:
    payload = _every_field(store.acceptance["id"])
    payload["check"] = "lint"
    named = read_check_run(create(store.project, CHECK_RUN, TASK, payload), 1)
    del payload["check"]
    unnamed = read_check_run(create(store.project, CHECK_RUN, TASK, payload), 2)

    assert named.check_name == "lint"
    assert unnamed.check is None
    assert unnamed.check_name == TASK


def _assert_repair_restores_commands(
    store: Store, field: str, bad_payload: JsonObject, repair: JsonValue
) -> None:
    expected = {command: _orchestra(store, *command).returncode for command in COMMANDS}
    bad = _store_unvalidated(store, bad_payload)
    _assert_names_record(_orchestra(store, "handoff"), bad)

    corrected = _run(
        store,
        "orchestra.canon",
        "correct",
        "--type",
        CHECK_RUN,
        "--id",
        bad["id"],
        "--payload",
        json.dumps({field: repair}),
    )
    assert corrected.returncode == 0, _output(corrected)

    for command, returncode in expected.items():
        result = _orchestra(store, *command)
        assert result.returncode == returncode, f"{command}: {_output(result)}"
        assert "Traceback" not in result.stderr, result.stderr
        assert f"field {field}:" not in _output(result), _output(result)


def test_missing_field_repair_by_canon_correct_restores_commands(store: Store) -> None:
    payload = _required(store.acceptance["id"])
    del payload["effort"]

    _assert_repair_restores_commands(store, "effort", payload, EFFORT)


def test_wrong_type_repair_by_canon_correct_restores_commands(store: Store) -> None:
    payload: JsonObject = {**_required(store.acceptance["id"]), "runner": 5}

    _assert_repair_restores_commands(store, "runner", payload, "orchestra")


def _corrected_pass(store: Store, subject: str) -> tuple[str, str]:
    payload: JsonObject = {**_required(store.acceptance["id"]), "result": "fail"}
    original = create(store.project, CHECK_RUN, subject, payload)
    successor = store.project.correct(original["id"], payload={"result": "pass"})["record"]
    return original["id"], successor["id"]


def test_valid_corrected_check_run_stays_in_current_output(store: Store) -> None:
    task_runs = _corrected_pass(store, TASK)
    _corrected_pass(store, "p0-run")
    task = store.project.resolve("score:work-item", TASK)["id"]

    verification = _orchestra(store, "view", "verification")
    status = _orchestra(store, "view", "status")
    metrics = _orchestra(store, "metrics", "phases", "--json")
    timeline = load_task_detail(store.project, task).timeline

    assert verification.returncode == 0, _output(verification)
    assert all(run in verification.stdout for run in task_runs), verification.stdout
    assert status.returncode == 0, _output(status)
    assert "criteria: 2 pass / 1 fail" in status.stdout, status.stdout
    assert metrics.returncode == 0, _output(metrics)
    rows = {row["phase"]: row for row in json.loads(metrics.stdout)}
    assert rows["p0"]["failed_check_runs"] == 1
    assert set(task_runs) <= {event.id for event in timeline}
