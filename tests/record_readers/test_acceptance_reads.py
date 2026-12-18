from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from record_readers.plant import plant, succeed

from orchestra.canon.backend import open_backend
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.project import Project
from orchestra.canon.revision import with_revision
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.score.planning.acceptance import acceptance_phase, read_acceptance

ACCEPTANCE = "score:acceptance"
WORK_ITEM = "score:work-item"
EFFORT = "alpha"
PHASE = "p1"
TASK = "t1"
NO_TYPED_ATTRIBUTE = "<no typed attribute>"
BODY = "## Description\n\nR1: One.\n\n## Approach\n\nDo."
SPEC_BODY = (
    "## Requirements\n\nR1: One.\n\n## Acceptance criteria\n\nR1 holds.\n\n## Constraints\n\nNone.\n\n"
    "## Non-goals\n\nNone.\n\n## Invariants\n\nNone.\n\n## Assumptions\n\nNone."
)
FROZEN_PATH = "tests/test_x.py"
FROZEN_NODE = f"{FROZEN_PATH}::test_x"
FROZEN_HASH = f"{FROZEN_PATH}:sha256:{'0' * 64}"

REQUIRED: tuple[str, ...] = ("method", "effort", "verify_command", "phase")
REQUIRED_WRONG: tuple[tuple[str, JsonValue], ...] = (
    ("method", "review"),
    ("effort", 5),
    ("verify_command", ["true"]),
    ("phase", 5),
)
OPTIONAL_WRONG: tuple[tuple[str, JsonValue], ...] = (
    ("criterion", 5),
    ("requirement", 5),
    ("requirements", "R1"),
    ("requirements", ["R1", 5]),
    ("test_ids", FROZEN_NODE),
    ("test_ids", [FROZEN_NODE, 5]),
    ("oracle_hashes", FROZEN_HASH),
    ("oracle_hashes", [FROZEN_HASH, 5]),
    ("oracle_policy", "strict"),
)
PRESENT: dict[str, tuple[JsonValue, str, object]] = {
    "phase": (PHASE, "phase", PHASE),
    "criterion": ("It works.", "criteria", "It works."),
    "requirement": ("R2", "requirement", "R2"),
    "requirements": (["R1"], "requirements", ("R1",)),
    "test_ids": ([FROZEN_NODE], "test_ids", (FROZEN_NODE,)),
    "oracle_hashes": ([FROZEN_HASH], "oracle_hashes", (FROZEN_HASH,)),
    "oracle_policy": ("frozen", "oracle_policy", "frozen"),
}
ABSENT: dict[str, object] = {
    "criterion": None,
    "requirement": None,
    "requirements": ("R2",),
    "test_ids": None,
    "oracle_hashes": None,
    "oracle_policy": None,
}

READ_COMMANDS: tuple[tuple[str, ...], ...] = (
    ("handoff",),
    ("view", "status"),
    ("view", "plan"),
    ("view", "verification"),
    ("brief", TASK),
    ("metrics", "phases"),
    ("review-brief", "--phase", PHASE, "--base", "HEAD"),
    ("store", "scan"),
)
AMEND_CHECK: tuple[str, ...] = (
    "workflow",
    "amend-check",
    "{id}",
    "--expected-revision",
    "{revision}",
    "--basis",
    "same checks",
    "--equivalent-command",
    "true && true",
)
ACTION_COMMANDS: tuple[tuple[str, ...], ...] = (
    ("store", "recover-evidence"),
    ("wave", "end", PHASE),
    ("task", "resume", TASK),
    ("task", "land", TASK, "--evidence", "{evidence}"),
)
COMMANDS = (*READ_COMMANDS, *ACTION_COMMANDS)
ALREADY_NAME_A_MISSING_REQUIRED_FIELD = frozenset(
    {
        ("view", "status"),
        ("view", "plan"),
        ("view", "verification"),
        ("store", "scan"),
        ("task", "land", TASK, "--evidence", "{evidence}"),
    }
)
MISSING_FIELD_COMMANDS = tuple(
    command for command in COMMANDS if command not in ALREADY_NAME_A_MISSING_REQUIRED_FIELD
)


@dataclass(frozen=True)
class Store:
    project: Project
    acceptance: Record

    @property
    def root(self) -> Path:
        return self.project.project_root


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True)


def _required() -> JsonObject:
    return {"method": "check", "effort": EFFORT, "verify_command": "true"}


def _valid() -> JsonObject:
    return {**_required(), "phase": PHASE, "requirement": "R1"}


@pytest.fixture
def store(tmp_path: Path) -> Store:
    project = make_project(tmp_path / "repo")
    _git(project.project_root, "add", "-A")
    _git(project.project_root, "commit", "-qm", "base", "--allow-empty")
    _git(project.project_root, "branch", f"phase/{PHASE}")
    tree = tmp_path / "tree"
    _git(project.project_root, "worktree", "add", "-q", "-b", "task-tree", str(tree))
    seed_effort(project, EFFORT, PHASE)
    effort = project.resolve("score:effort", EFFORT)
    project.update(effort["id"], record_type="score:effort", payload={"autonomy": "auto-phases"})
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
    task = create(
        project,
        WORK_ITEM,
        TASK,
        {
            "title": "Task",
            "assignee": "subagent",
            "effort": EFFORT,
            "phase": PHASE,
            "kind": "deliver",
            "requirements": ["R1"],
            "write_root": str(tree),
            "dispatch_id": "dispatch",
            "dispatch_started_at": "2026-01-01T00:00:00+00:00",
        },
        BODY,
    )
    project.update(task["id"], record_type=WORK_ITEM, transition="in_progress")
    acceptance = plant(project, ACCEPTANCE, TASK, _valid())
    return Store(project, acceptance)


def _store_unvalidated(store: Store, record_id: str, payload: JsonObject) -> Record:
    backend = open_backend(store.project.store_path)
    current = store.project.get(record_id, record_type=ACCEPTANCE)
    changed = Record(**current)
    changed.pop("derived", None)
    changed["payload"] = payload
    backend.write_record(with_revision(changed), expected_revision=current["revision"])
    return store.project.get(record_id, record_type=ACCEPTANCE)


def _without(store: Store, field: str) -> Record:
    payload: JsonObject = {k: v for k, v in _valid().items() if k != field}
    return _store_unvalidated(store, store.acceptance["id"], payload)


def _with_wrong(store: Store, field: str, value: JsonValue) -> Record:
    return _store_unvalidated(store, store.acceptance["id"], {**_valid(), field: value})


def _run(store: Store, module: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", module, *args], cwd=store.root, capture_output=True, text=True
    )


def _orchestra(store: Store, *args: str) -> subprocess.CompletedProcess[str]:
    return _run(store, "orchestra.cli", *args)


def _arrange(store: Store, command: tuple[str, ...]) -> None:
    if command[:2] != ("wave", "end"):
        return
    task = store.project.resolve(WORK_ITEM, TASK)
    store.project.update(task["id"], record_type=WORK_ITEM, transition="done")
    tree = store.root.parent / "tree"
    _git(tree, "commit", "-qm", "work", "--allow-empty")
    _git(tree, "branch", f"task/{PHASE}/{TASK}")


def _command(
    store: Store, command: tuple[str, ...], record: Record
) -> subprocess.CompletedProcess[str]:
    evidence = store.root.parent / "evidence.json"
    evidence.write_text(
        json.dumps(
            {
                "subject": TASK,
                "kind": "deliver",
                "result": "pass",
                "verdict": "pass",
                "evidence": "done",
            }
        )
    )
    values = {
        "{id}": record["id"],
        "{revision}": record["revision"],
        "{evidence}": str(evidence),
    }
    return _orchestra(store, *(values.get(part, part) for part in command))


def _output(result: subprocess.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


def _assert_fails_cleanly(result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode != 0, _output(result)
    assert "Traceback" not in result.stderr, result.stderr


def _assert_names_record(result: subprocess.CompletedProcess[str], bad: Record) -> None:
    _assert_fails_cleanly(result)
    assert bad["id"] in _output(result), _output(result)


def _assert_names_field(result: subprocess.CompletedProcess[str], bad: Record, field: str) -> None:
    _assert_fails_cleanly(result)
    named = re.search(rf"{re.escape(bad['id'])}\b[^\n]* {field}: ", _output(result))
    assert named, _output(result)


@pytest.mark.parametrize("field", REQUIRED)
def test_missing_field_in_handoff_names_record_and_names_field(store: Store, field: str) -> None:
    bad = _without(store, field)

    result = _orchestra(store, "handoff")

    _assert_names_record(result, bad)
    _assert_names_field(result, bad, field)


@pytest.mark.parametrize(("field", "value"), [*REQUIRED_WRONG, *OPTIONAL_WRONG])
def test_wrong_type_in_handoff_names_record_and_names_field(
    store: Store, field: str, value: JsonValue
) -> None:
    bad = _with_wrong(store, field, value)

    result = _orchestra(store, "handoff")

    _assert_names_record(result, bad)
    _assert_names_field(result, bad, field)


@pytest.mark.parametrize("command", MISSING_FIELD_COMMANDS, ids=" ".join)
def test_missing_field_fails_each_command_and_names_record_and_names_field(
    store: Store, command: tuple[str, ...]
) -> None:
    _arrange(store, command)
    bad = _without(store, "verify_command")

    result = _command(store, command, bad)

    _assert_names_record(result, bad)
    _assert_names_field(result, bad, "verify_command")


@pytest.mark.parametrize("command", COMMANDS, ids=" ".join)
def test_wrong_type_fails_each_command_and_names_record_and_names_field(
    store: Store, command: tuple[str, ...]
) -> None:
    _arrange(store, command)
    bad = _with_wrong(store, "criterion", 5)

    result = _command(store, command, bad)

    _assert_names_record(result, bad)
    _assert_names_field(result, bad, "criterion")


def test_status_ignores_acceptances_outside_its_read_scope(store: Store) -> None:
    before = _orchestra(store, "status")
    assert before.returncode == 0, before.stderr

    _with_wrong(store, "criterion", 5)
    after = _orchestra(store, "status")
    assert after.returncode == 0, after.stderr
    assert after.stdout == before.stdout


@pytest.mark.parametrize("field", list(ABSENT))
def test_absent_optional_field_has_one_typed_result(store: Store, field: str) -> None:
    payload: JsonObject = {
        **_required(),
        **{name: stored for name, (stored, _, _) in PRESENT.items() if name != field},
    }
    record = Record(**store.acceptance)
    record["payload"] = payload

    acceptance = read_acceptance(record)

    expected = {attribute: typed for _, attribute, typed in PRESENT.values()}
    if field != "requirements":
        expected["requirements"] = ("R1",)
    expected[PRESENT[field][1]] = ABSENT[field]
    assert {
        attribute: getattr(acceptance, attribute, NO_TYPED_ATTRIBUTE) for attribute in expected
    } == expected
    _store_unvalidated(
        store, store.acceptance["id"], {k: v for k, v in _valid().items() if k != field}
    )
    for command in (("handoff",), ("store", "scan")):
        result = _orchestra(store, *command)
        assert result.returncode == 0, _output(result)


def _retired_copy(store: Store, state: str) -> Record:
    old = plant(store.project, ACCEPTANCE, f"{TASK}-old", _valid())
    if state == "superseded":
        predecessor, _successor = succeed(store.project, old, {"criterion": "next"})
        return predecessor
    successor = plant(store.project, ACCEPTANCE, f"{TASK}-new", _valid())
    backend = open_backend(store.project.store_path)
    changed = Record(**store.project.get(successor["id"], record_type=ACCEPTANCE))
    changed.pop("derived", None)
    changed["relationships"] = {"corrects": [old["id"]]}
    backend.write_record(with_revision(changed), expected_revision=successor["revision"])
    return store.project.get(old["id"], record_type=ACCEPTANCE)


@pytest.mark.parametrize("state", ["superseded", "corrected"])
def test_wrong_type_is_left_out_when_retired_and_names_record_when_live(
    store: Store, state: str
) -> None:
    old = _retired_copy(store, state)
    expected = {command: _orchestra(store, *command).returncode for command in READ_COMMANDS}
    _store_unvalidated(store, old["id"], {**_valid(), "criterion": 5})

    for command, returncode in expected.items():
        result = _orchestra(store, *command)
        assert result.returncode == returncode, f"{command}: {_output(result)}"
        assert old["id"] not in result.stderr, result.stderr

    bad = _with_wrong(store, "criterion", 5)
    result = _orchestra(store, "handoff")
    _assert_names_record(result, bad)
    _assert_names_field(result, bad, "criterion")


def _assert_public_repair_is_refused(
    store: Store, field: str, bad_payload: JsonObject, verb: str, repair: JsonObject
) -> None:
    bad = _store_unvalidated(store, store.acceptance["id"], bad_payload)
    _assert_names_field(_orchestra(store, "handoff"), bad, field)

    repaired = _run(
        store,
        "orchestra.canon",
        verb,
        "--type",
        ACCEPTANCE,
        "--id",
        bad["id"],
        "--payload",
        json.dumps(repair),
    )
    assert repaired.returncode != 0, _output(repaired)
    assert "is retired" in _output(repaired), _output(repaired)
    assert "Traceback" not in repaired.stderr, repaired.stderr
    _assert_names_field(_orchestra(store, "handoff"), bad, field)


def test_amend_check_refuses_a_retired_acceptance(store: Store) -> None:
    result = _command(store, AMEND_CHECK, store.acceptance)

    assert result.returncode != 0, _output(result)
    assert "invalid choice" in _output(result), _output(result)
    assert "Traceback" not in result.stderr, result.stderr


def test_missing_field_repair_by_canon_update_is_refused(store: Store) -> None:
    payload = _valid()
    del payload["verify_command"]

    _assert_public_repair_is_refused(
        store, "verify_command", payload, "update", {"verify_command": "true"}
    )


def test_wrong_type_repair_by_canon_supersede_is_refused(store: Store) -> None:
    payload: JsonObject = {**_valid(), "criterion": 5}

    _assert_public_repair_is_refused(
        store, "criterion", payload, "supersede", {"criterion": "It works."}
    )


@pytest.mark.parametrize("phase_payload", [{}, {"phase": 5}])
def test_phase_owner_rejects_invalid_values(store: Store, phase_payload: JsonObject) -> None:
    record = Record(**store.acceptance)
    record["payload"] = {**_required(), **phase_payload}

    with pytest.raises(RecordShapeError, match="phase"):
        read_acceptance(record)
    with pytest.raises(RecordShapeError, match="phase"):
        acceptance_phase(record)


@pytest.mark.parametrize(("phase", "expected"), [("", None), (PHASE, PHASE)])
def test_phase_owner_reads_valid_values(store: Store, phase: str, expected: str | None) -> None:
    record = Record(**store.acceptance)
    record["payload"] = {**_required(), "phase": phase}

    assert read_acceptance(record).phase == expected
    assert acceptance_phase(record) == expected
