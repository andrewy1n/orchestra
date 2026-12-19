from __future__ import annotations

import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort
from record_readers.plant import plant

from orchestra.canon.backend import open_backend
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.project import Project
from orchestra.canon.revision import with_revision
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.score.planning.work_item import read_work_item, work_item_phase

WORK_ITEM = "score:work-item"
EFFORT = "alpha"
PHASE = "p1"
VALID_TASK = "t1"
TASK = "t2"
NO_TYPED_ATTRIBUTE = "<no typed attribute>"
BODY = "## Description\n\nR1: One.\n\n## Approach\n\nDo."
SPEC_BODY = (
    "## Requirements\n\nR1: One.\n\n## Acceptance criteria\n\nR1 holds.\n\n## Constraints\n\nNone.\n\n"
    "## Non-goals\n\nNone.\n\n## Invariants\n\nNone.\n\n## Assumptions\n\nNone."
)

REQUIRED_WRONG: tuple[tuple[str, JsonValue], ...] = (
    ("title", 5),
    ("assignee", 5),
    ("effort", 5),
    ("phase", 5),
)
OPTIONAL_WRONG: tuple[tuple[str, JsonValue], ...] = (
    ("kind", 5),
    ("executor", 5),
    ("requirements", "R1"),
    ("requirements", ["R1", 5]),
    ("touches", "src/a.py"),
    ("decisions", "d1"),
    ("source_reviews", "review"),
    ("depends_on", "t1"),
    ("size", 5),
    ("estimate_minutes", "5"),
    ("profile", 5),
    ("needs", "python"),
    ("needs", ["python", 5]),
    ("attempts", "1"),
    ("write_root", 5),
    ("dispatch_id", 5),
    ("dispatch_started_at", 5),
)
PRESENT: dict[str, tuple[JsonValue, object]] = {
    "phase": (PHASE, PHASE),
    "kind": ("deliver", "deliver"),
    "executor": ("inline", "inline"),
    "requirements": (["R1"], ("R1",)),
    "touches": (["src/a.py"], ("src/a.py",)),
    "decisions": (["d1"], ("d1",)),
    "source_reviews": (["review@revision"], ("review@revision",)),
    "depends_on": ([VALID_TASK], (VALID_TASK,)),
    "size": ("S", "S"),
    "estimate_minutes": (4, 4),
    "profile": ("careful", "careful"),
    "needs": (["python"], ("python",)),
    "attempts": (2, 2),
    "write_root": ("/work/tree", "/work/tree"),
    "dispatch_id": ("dispatch", "dispatch"),
    "dispatch_started_at": ("2026-01-01T00:00:00+00:00", "2026-01-01T00:00:00+00:00"),
}
ABSENT: dict[str, object] = {
    "kind": None,
    "executor": None,
    "requirements": (),
    "touches": (),
    "decisions": (),
    "source_reviews": (),
    "depends_on": (),
    "size": None,
    "estimate_minutes": None,
    "profile": None,
    "needs": (),
    "attempts": 0,
    "write_root": "",
    "dispatch_id": None,
    "dispatch_started_at": None,
}

READ_COMMANDS: tuple[tuple[str, ...], ...] = (
    ("handoff",),
    ("status",),
    ("view", "status"),
    ("view", "plan"),
    ("view", "verification"),
    ("brief", TASK),
    ("gate", PHASE),
    ("metrics", "phases"),
    ("review-brief", "--phase", PHASE, "--base", "HEAD"),
    ("store", "scan"),
)
TASK_COMMANDS: tuple[tuple[str, ...], ...] = (
    ("wave", "start", PHASE),
    ("task", "resume", TASK),
    ("task", "land", TASK, "--evidence", "{evidence}"),
)
COMMANDS = (*READ_COMMANDS, *TASK_COMMANDS)


@dataclass(frozen=True)
class Store:
    project: Project
    task: Record

    @property
    def root(self) -> Path:
        return self.project.project_root


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True)


def _required() -> JsonObject:
    return {"title": "Task", "assignee": "", "effort": EFFORT}


def _valid() -> JsonObject:
    return {**_required(), "phase": PHASE, "kind": "deliver", "requirements": ["R1"]}


@pytest.fixture
def store(tmp_path: Path) -> Store:
    project = make_project(tmp_path / "repo")
    _git(project.project_root, "add", "-A")
    _git(project.project_root, "commit", "-qm", "base", "--allow-empty")
    seed_effort(project, EFFORT, PHASE)
    phase = project.list("score:phase")[0]
    project.update(
        phase["id"],
        record_type="score:phase",
        transition="in_progress",
        body=f"{phase.get('body') or ''}\n\n## Landing\n",
    )
    _git(project.project_root, "branch", f"phase/{PHASE}")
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
    create(project, WORK_ITEM, VALID_TASK, _valid(), BODY)
    task = create(project, WORK_ITEM, TASK, _valid(), BODY)
    project.update(task["id"], record_type=WORK_ITEM, transition="in_progress")
    plant(
        project,
        "score:acceptance",
        VALID_TASK,
        {
            "requirement": "R1",
            "method": "check",
            "phase": PHASE,
            "effort": EFFORT,
            "verify_command": "true",
        },
    )
    return Store(project, project.get(task["id"], record_type=WORK_ITEM))


def _store_unvalidated(store: Store, payload: JsonObject) -> Record:
    backend = open_backend(store.project.store_path)
    current = store.project.get(store.task["id"], record_type=WORK_ITEM)
    changed = Record(**current)
    changed.pop("derived", None)
    changed["payload"] = payload
    backend.write_record(with_revision(changed), expected_revision=current["revision"])
    return store.project.get(store.task["id"], record_type=WORK_ITEM)


def _without(store: Store, field: str) -> Record:
    return _store_unvalidated(store, {k: v for k, v in _valid().items() if k != field})


def _with_wrong(store: Store, field: str, value: JsonValue) -> Record:
    return _store_unvalidated(store, {**_valid(), field: value})


def _run(store: Store, module: str, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", module, *args], cwd=store.root, capture_output=True, text=True
    )


def _orchestra(store: Store, *args: str) -> subprocess.CompletedProcess[str]:
    return _run(store, "orchestra.cli", *args)


def _task_command(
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
    values = {"{revision}": record["revision"], "{evidence}": str(evidence)}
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


@pytest.mark.parametrize("field", [name for name, _ in REQUIRED_WRONG])
def test_missing_field_in_handoff_names_record(store: Store, field: str) -> None:
    bad = _without(store, field)

    _assert_names_record(_orchestra(store, "handoff"), bad)


@pytest.mark.parametrize("field", [name for name, _ in REQUIRED_WRONG])
def test_missing_field_in_handoff_names_field(store: Store, field: str) -> None:
    bad = _without(store, field)

    _assert_names_field(_orchestra(store, "handoff"), bad, field)


@pytest.mark.parametrize(("field", "value"), [*REQUIRED_WRONG, *OPTIONAL_WRONG])
def test_wrong_type_in_handoff_names_record_and_names_field(
    store: Store, field: str, value: JsonValue
) -> None:
    bad = _with_wrong(store, field, value)

    result = _orchestra(store, "handoff")

    _assert_names_record(result, bad)
    _assert_names_field(result, bad, field)


@pytest.mark.parametrize("command", COMMANDS, ids=" ".join)
def test_missing_field_fails_each_command_and_names_record_and_names_field(
    store: Store, command: tuple[str, ...]
) -> None:
    bad = _without(store, "effort")

    result = _task_command(store, command, bad)

    _assert_names_record(result, bad)
    _assert_names_field(result, bad, "effort")


@pytest.mark.parametrize("command", COMMANDS, ids=" ".join)
def test_wrong_type_fails_each_command_and_names_record_and_names_field(
    store: Store, command: tuple[str, ...]
) -> None:
    bad = _with_wrong(store, "title", 5)

    result = _task_command(store, command, bad)

    _assert_names_record(result, bad)
    _assert_names_field(result, bad, "title")


@pytest.mark.parametrize("field", list(ABSENT))
def test_absent_optional_field_has_one_typed_result(store: Store, field: str) -> None:
    plant(
        store.project,
        "score:decision",
        "d1",
        {"choice": "c", "alternatives": "a", "phase": PHASE, "effort": EFFORT},
    )
    payload: JsonObject = {
        **_required(),
        **{name: stored for name, (stored, _) in PRESENT.items() if name != field},
    }
    record = Record(**store.task)
    record["payload"] = payload

    item = read_work_item(record)

    expected = {name: typed for name, (_, typed) in PRESENT.items()}
    expected[field] = ABSENT[field]
    assert {name: getattr(item, name, NO_TYPED_ATTRIBUTE) for name in PRESENT} == expected
    _store_unvalidated(store, {k: v for k, v in payload.items() if k != "source_reviews"})
    for command in (("handoff",), ("store", "scan")):
        result = _orchestra(store, *command)
        assert result.returncode == 0, _output(result)


def _assert_repair_restores_commands(
    store: Store, field: str, bad_payload: JsonObject, verb: str, repair: JsonObject
) -> None:
    expected = {command: _orchestra(store, *command).returncode for command in READ_COMMANDS}
    bad = _store_unvalidated(store, bad_payload)
    _assert_names_field(_orchestra(store, "handoff"), bad, field)

    repaired = _run(
        store,
        "orchestra.canon",
        verb,
        "--type",
        WORK_ITEM,
        "--id",
        bad["id"],
        "--payload",
        json.dumps(repair),
    )
    assert repaired.returncode == 0, _output(repaired)

    for command, returncode in expected.items():
        result = _orchestra(store, *command)
        assert result.returncode == returncode, f"{command}: {_output(result)}"
        assert "Traceback" not in result.stderr, result.stderr
        assert f"field {field}:" not in _output(result), _output(result)


def test_missing_field_repair_by_canon_update_names_field_then_restores_commands(
    store: Store,
) -> None:
    payload = _valid()
    del payload["effort"]

    _assert_repair_restores_commands(store, "effort", payload, "update", {"effort": EFFORT})


def test_wrong_type_repair_by_canon_supersede_names_field_then_restores_commands(
    store: Store,
) -> None:
    payload: JsonObject = {**_valid(), "title": 5}

    _assert_repair_restores_commands(store, "title", payload, "supersede", {"title": "Task"})


@pytest.mark.parametrize("phase_payload", [{}, {"phase": 5}])
def test_phase_owner_rejects_invalid_values(store: Store, phase_payload: JsonObject) -> None:
    record = Record(**store.task)
    record["payload"] = {**_required(), **phase_payload}

    with pytest.raises(RecordShapeError, match="phase"):
        read_work_item(record)
    with pytest.raises(RecordShapeError, match="phase"):
        work_item_phase(record)


@pytest.mark.parametrize(("phase", "expected"), [("", None), (PHASE, PHASE)])
def test_phase_owner_reads_valid_values(store: Store, phase: str, expected: str | None) -> None:
    record = Record(**store.task)
    record["payload"] = {**_required(), "phase": phase}

    assert read_work_item(record).phase == expected
    assert work_item_phase(record) == expected
