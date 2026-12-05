from __future__ import annotations

import json
import re
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import FrameType, SimpleNamespace

import pytest
from canon_support import create, make_project, seed_effort

import orchestra
from orchestra.canon import sqlite_backend
from orchestra.canon.backend import open_backend
from orchestra.canon.check_run import read_check_run
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.project import Project
from orchestra.canon.revision import with_revision
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.cli import main
from orchestra.score.facts.view_facts import effort_of
from orchestra.score.facts.work_item_facts import record_scope
from orchestra.score.planning.effort import record_effort
from orchestra.tuner.authoring.oracle_red import is_assertion_level_red
from orchestra.tuner.evidence.check_signing import verify_result
from orchestra.views.read.journal import load_journal
from orchestra.views.read.task import load_task_detail

CHECK_RUN = "tuner:check-run"
WORK_ITEM = "score:work-item"
ACCEPTANCE = "score:acceptance"
RECORD_TYPES = frozenset({CHECK_RUN, WORK_ITEM, ACCEPTANCE})
EFFORT = "alpha"
PHASE = "p1"
DONE_PHASE = "p0"
TASK = "t1"
DONE_TASK = "t0"
NODE = "tests/test_x.py::test_a"
RED_BODY = f"E       assert 1 == 2\nFAILED {NODE} - AssertionError: assert 1 == 2\n"
SPEC_BODY = (
    "## Requirements\n\nR1: One.\n\n## Acceptance criteria\n\nR1 holds.\n\n## Constraints\n\nNone.\n\n"
    "## Non-goals\n\nNone.\n\n## Invariants\n\nNone.\n\n## Assumptions\n\nNone."
)
ITEM_BODY = "## Description\n\nR1: One.\n\n## Approach\n\nDo."
CONFIG = """\
[verify.unit]
runner = ["python3", "-m", "pytest", "{tests}", "--junitxml={report}"]

[checks.records]
kind = "static"
plugin = "analyze"
gate = "block"

[levels.spec]
trigger = "spec-approve"
budget = 60
checks = ["records"]
"""

ORCHESTRA_DIR = Path(orchestra.__file__).resolve().parent
OWNER_MODULES = frozenset({"score/planning/work_item.py", "score/planning/acceptance.py"})
GENERIC_PREFIX = "canon/"
FILTER_HELPER = "canon/payload_view.py"


@dataclass(frozen=True)
class Store:
    project: Project
    spec: Record
    task: Record
    manual: Record
    run: Record
    red: Record

    @property
    def root(self) -> Path:
        return self.project.project_root


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=True)


def _work_item(phase: str) -> JsonObject:
    return {
        "title": "Task",
        "assignee": "subagent",
        "effort": EFFORT,
        "phase": phase,
        "kind": "deliver",
        "requirements": ["R1"],
    }


def _acceptance(phase: str, method: str = "check") -> JsonObject:
    return {
        "requirement": "R1",
        "method": method,
        "phase": phase,
        "effort": EFFORT,
        "criterion": "R1 holds",
        "verify_command": "true",
    }


def _check_run(criterion: str, method: str = "check", result: str = "pass") -> JsonObject:
    return {
        "criterion_id": criterion,
        "revision": "abc123",
        "result": result,
        "effort": EFFORT,
        "method": method,
        "signed_by": "",
    }


@pytest.fixture
def store(tmp_path: Path) -> Store:
    project = make_project(tmp_path / "repo")
    root = project.project_root
    (root / "orchestra.toml").write_text(CONFIG, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base", "--allow-empty")
    seed_effort(project, EFFORT, PHASE)
    phase = project.list("score:phase")[0]
    project.update(phase["id"], record_type="score:phase", transition="in_progress")
    done = create(
        project, "score:phase", DONE_PHASE, {"title": "Done", "ordinal": 0, "effort": EFFORT}
    )
    project.update(done["id"], record_type="score:phase", transition="in_progress")
    project.update(done["id"], record_type="score:phase", transition="done")
    spec = create(
        project,
        "score:specification",
        PHASE,
        {"weight": "full", "phase": PHASE, "effort": EFFORT, "requirements": ["R1"]},
        SPEC_BODY,
    )
    create(project, WORK_ITEM, DONE_TASK, _work_item(DONE_PHASE), ITEM_BODY)
    finished = create(project, ACCEPTANCE, DONE_TASK, _acceptance(DONE_PHASE))
    create(project, CHECK_RUN, DONE_TASK, _check_run(finished["id"]))
    task = create(project, WORK_ITEM, TASK, _work_item(PHASE), ITEM_BODY)
    project.update(task["id"], record_type=WORK_ITEM, transition="in_progress")
    manual = create(project, ACCEPTANCE, TASK, _acceptance(PHASE, "manual"))
    run = create(project, CHECK_RUN, TASK, _check_run(manual["id"], "manual"))
    checked = create(project, ACCEPTANCE, TASK, _acceptance(PHASE, "tdd"))
    red = create(
        project,
        CHECK_RUN,
        TASK,
        {**_check_run(checked["id"], "tdd", "fail"), "failing_node_ids": [NODE]},
        RED_BODY,
    )
    return Store(project, spec, task, manual, run, red)


def _rewrite(store: Store, record_type: str, record_id: str, payload: JsonObject) -> Record:
    backend = open_backend(store.project.store_path)
    current = store.project.get(record_id, record_type=record_type)
    changed = Record(**current)
    changed.pop("derived", None)
    changed["payload"] = payload
    backend.write_record(with_revision(changed), expected_revision=current["revision"])
    return store.project.get(record_id, record_type=record_type)


def _insert(store: Store, template: Record, payload: JsonObject) -> Record:
    backend = open_backend(store.project.store_path)
    record = Record(**template)
    record.pop("derived", None)
    record["id"] = backend.new_id()
    record["payload"] = payload
    return backend.create_record(with_revision(record))


def _orchestra(store: Store, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", *args],
        cwd=store.root,
        input=stdin,
        capture_output=True,
        text=True,
    )


def _output(result: subprocess.CompletedProcess[str]) -> str:
    return result.stdout + result.stderr


def _assert_names(result: subprocess.CompletedProcess[str], bad: Record, field: str) -> None:
    output = _output(result)
    assert result.returncode != 0, output
    assert "Traceback" not in result.stderr, result.stderr
    assert re.search(rf"{re.escape(bad['id'])}\b[^\n]*\b{field}\b[^\n]*", output), output


def _review_spec(store: Store) -> subprocess.CompletedProcess[str]:
    return _orchestra(
        store,
        "workflow",
        "review",
        PHASE,
        "spec",
        "--artifact",
        store.spec["id"],
        "--authority",
        "user-approval",
        "--basis",
        "ok",
    )


def _superseded_work_item(store: Store) -> Record:
    old = create(store.project, WORK_ITEM, f"{TASK}-old", _work_item(PHASE), ITEM_BODY)
    store.project.supersede(old["id"], record_type=WORK_ITEM, payload={"title": "Next"})
    return store.project.get(old["id"], record_type=WORK_ITEM)


BAD_WORK_ITEMS: tuple[tuple[str, JsonObject], ...] = (
    ("missing-effort", {k: v for k, v in _work_item(PHASE).items() if k != "effort"}),
    ("missing-title", {k: v for k, v in _work_item(PHASE).items() if k != "title"}),
    ("wrong-title", {**_work_item(PHASE), "title": 5}),
    ("wrong-depends-on", {**_work_item(PHASE), "depends_on": "t0"}),
)


def test_review_of_valid_records_succeeds(store: Store) -> None:
    result = _review_spec(store)

    assert result.returncode == 0, _output(result)
    assert "reviewed spec" in result.stdout, result.stdout


@pytest.mark.parametrize(
    "payload", [p for _, p in BAD_WORK_ITEMS], ids=[n for n, _ in BAD_WORK_ITEMS]
)
def test_review_skips_bad_superseded_work_item(store: Store, payload: JsonObject) -> None:
    old = _superseded_work_item(store)
    _rewrite(store, WORK_ITEM, old["id"], payload)

    result = _review_spec(store)

    assert result.returncode == 0, _output(result)


@pytest.mark.parametrize(
    ("field", "payload"),
    [
        ("effort", {k: v for k, v in _work_item(PHASE).items() if k != "effort"}),
        ("title", {**_work_item(PHASE), "title": 5}),
    ],
    ids=["missing", "wrong-type"],
)
def test_review_of_bad_live_work_item_names_record_and_field(
    store: Store, field: str, payload: JsonObject
) -> None:
    bad = _rewrite(store, WORK_ITEM, store.task["id"], payload)

    _assert_names(_review_spec(store), bad, field)


@pytest.mark.parametrize("state", ["superseded", "corrected"])
def test_review_skips_bad_retired_acceptance(store: Store, state: str) -> None:
    old = create(store.project, ACCEPTANCE, f"{TASK}-old", _acceptance(PHASE))
    if state == "superseded":
        store.project.supersede(old["id"], record_type=ACCEPTANCE, payload={"criterion": "next"})
    else:
        successor = create(store.project, ACCEPTANCE, f"{TASK}-new", _acceptance(PHASE))
        backend = open_backend(store.project.store_path)
        changed = Record(**store.project.get(successor["id"], record_type=ACCEPTANCE))
        changed.pop("derived", None)
        changed["relationships"] = {"corrects": [old["id"]]}
        backend.write_record(with_revision(changed), expected_revision=successor["revision"])
    _rewrite(store, ACCEPTANCE, old["id"], {**_acceptance(PHASE), "claim": 5})

    result = _review_spec(store)

    assert result.returncode == 0, _output(result)


def _transcripts(store: Store) -> Path:
    root = store.root.parent / "transcripts"
    path = root / "proj" / "s1.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    events = [
        {"type": "user", "sessionId": "s1", "cwd": str(store.root), "timestamp": stamp}
        for stamp in ("2000-01-01T00:00:00Z", "2100-01-01T00:00:00Z")
    ]
    path.write_text("".join(json.dumps(event) + "\n" for event in events), encoding="utf-8")
    return root


def _sessions_report(store: Store) -> subprocess.CompletedProcess[str]:
    return _orchestra(store, "sessions", "report", "--records", str(_transcripts(store)))


def _check_run_count(result: subprocess.CompletedProcess[str]) -> int:
    assert result.returncode == 0, _output(result)
    row: dict[str, dict[str, dict[str, int]]] = json.loads(result.stdout.splitlines()[0])
    return row["records"]["by_type"][CHECK_RUN]


REQUIRED_WRONG: tuple[tuple[str, JsonValue], ...] = (
    ("criterion_id", 5),
    ("revision", 5),
    ("result", "maybe"),
    ("effort", 5),
    ("method", 5),
    ("signed_by", 5),
)
REQUIRED = tuple(name for name, _ in REQUIRED_WRONG)
SOME_WRONG: tuple[tuple[str, JsonValue], ...] = (
    *REQUIRED_WRONG,
    ("runner", 5),
    ("failing_node_ids", "t::a"),
)


def test_sessions_report_counts_valid_check_runs(store: Store) -> None:
    assert _check_run_count(_sessions_report(store)) == 3


@pytest.mark.parametrize("field", REQUIRED)
def test_sessions_report_names_check_run_with_missing_field(store: Store, field: str) -> None:
    payload = {k: v for k, v in _check_run(store.manual["id"]).items() if k != field}
    bad = _insert(store, store.run, payload)

    _assert_names(_sessions_report(store), bad, field)


@pytest.mark.parametrize(("field", "value"), SOME_WRONG)
def test_sessions_report_names_check_run_with_wrong_type(
    store: Store, field: str, value: JsonValue
) -> None:
    bad = _insert(store, store.run, {**_check_run(store.manual["id"]), field: value})

    _assert_names(_sessions_report(store), bad, field)


def test_sessions_report_leaves_out_bad_corrected_check_run(store: Store) -> None:
    original = create(store.project, CHECK_RUN, TASK, _check_run(store.manual["id"]))
    store.project.correct(original["id"], payload={"revision": "def456"})
    _rewrite(store, CHECK_RUN, original["id"], {**_check_run(store.manual["id"]), "effort": 5})

    assert _check_run_count(_sessions_report(store)) == 4


def _assertion_red(
    store: Store, record: Record | JsonObject, *, stdin: bool = False
) -> subprocess.CompletedProcess[str]:
    if stdin:
        return _orchestra(store, "verify", "assertion-red", stdin=json.dumps(record))
    path = store.root.parent / "run.json"
    path.write_text(json.dumps(record), encoding="utf-8")
    return _orchestra(store, "verify", "assertion-red", str(path))


def _red_without(store: Store, field: str) -> Record:
    record = Record(**store.red)
    record["payload"] = {k: v for k, v in store.red["payload"].items() if k != field}
    return record


def _red_with(store: Store, field: str, value: JsonValue) -> Record:
    record = Record(**store.red)
    record["payload"] = {**store.red["payload"], field: value}
    return record


@pytest.mark.parametrize(
    ("changes", "returncode"),
    [
        ({}, 0),
        ({"result": "pass"}, 1),
        ({"failing_node_ids": []}, 1),
    ],
    ids=["red", "pass", "no-nodes"],
)
def test_assertion_red_classifies_valid_check_run(
    store: Store, changes: JsonObject, returncode: int
) -> None:
    record = Record(**store.red)
    record["payload"] = {**store.red["payload"], **changes}

    result = _assertion_red(store, record)

    assert result.returncode == returncode, _output(result)
    assert _output(result) == ""


def test_assertion_red_treats_absent_failing_nodes_as_not_red(store: Store) -> None:
    result = _assertion_red(store, _red_without(store, "failing_node_ids"))

    assert result.returncode == 1, _output(result)
    assert _output(result) == ""


def test_assertion_red_keeps_flat_input_without_record_identity(store: Store) -> None:
    flat: JsonObject = {"result": "fail", "failing_node_ids": [NODE], "body": RED_BODY}

    result = _assertion_red(store, flat, stdin=True)

    assert result.returncode == 0, _output(result)


@pytest.mark.parametrize("field", REQUIRED)
def test_assertion_red_names_check_run_with_missing_field(store: Store, field: str) -> None:
    bad = _red_without(store, field)

    _assert_names(_assertion_red(store, bad), bad, field)


@pytest.mark.parametrize(("field", "value"), [*SOME_WRONG, ("result", 5), ("failing_node_ids", 5)])
def test_assertion_red_names_check_run_with_wrong_type(
    store: Store, field: str, value: JsonValue
) -> None:
    bad = _red_with(store, field, value)

    _assert_names(_assertion_red(store, bad), bad, field)


def test_assertion_red_names_bad_check_run_from_stdin(store: Store) -> None:
    bad = _red_without(store, "result")

    _assert_names(_assertion_red(store, bad, stdin=True), bad, "result")


@pytest.mark.parametrize("read", [record_effort, record_scope, effort_of])
def test_effort_read_of_check_run_without_effort_names_record_and_field(
    store: Store, read: Callable[[Record], object]
) -> None:
    bad = _red_without(store, "effort")

    with pytest.raises(RecordShapeError, match=rf"{bad['id']}: field effort: is required"):
        read(bad)


class _Reads:
    def __init__(self) -> None:
        self.owned = 0
        self.direct: set[str] = set()

    def note(self, record_type: str, key: str, frame: FrameType | None) -> None:
        while frame is not None:
            path = Path(frame.f_code.co_filename)
            if not path.is_relative_to(ORCHESTRA_DIR):
                return
            module = path.relative_to(ORCHESTRA_DIR).as_posix()
            if module == FILTER_HELPER:
                frame = frame.f_back
                continue
            if module in OWNER_MODULES or module.startswith(GENERIC_PREFIX):
                self.owned += 1
            else:
                self.direct.add(f"{module}:{frame.f_code.co_name} reads {record_type} {key}")
            return


class _TracedPayload(dict[str, JsonValue]):
    def __init__(self, reads: _Reads, record_type: str, payload: JsonObject) -> None:
        super().__init__(payload)
        self.reads = reads
        self.record_type = record_type

    def __getitem__(self, key: str) -> JsonValue:
        self.reads.note(self.record_type, key, sys._getframe(1))
        return super().__getitem__(key)

    def get(  # pyright: ignore[reportIncompatibleMethodOverride]
        self, key: str, default: JsonValue = None
    ) -> JsonValue:
        self.reads.note(self.record_type, key, sys._getframe(1))
        return super().get(key, default)

    def __contains__(self, key: object) -> bool:
        self.reads.note(self.record_type, str(key), sys._getframe(1))
        return super().__contains__(key)


def _trace(monkeypatch: pytest.MonkeyPatch) -> _Reads:
    reads = _Reads()

    def loads(text: str) -> JsonValue:
        value: JsonValue = json.loads(text)
        if isinstance(value, dict):
            record_type = value.get("record_type")
            payload = value.get("payload")
            if (
                isinstance(record_type, str)
                and record_type in RECORD_TYPES
                and isinstance(payload, dict)
            ):
                value["payload"] = _TracedPayload(reads, record_type, payload)
        return value

    monkeypatch.setattr(sqlite_backend, "json", SimpleNamespace(loads=loads, dumps=json.dumps))
    return reads


def _command(*args: str) -> Callable[[Store], None]:
    def action(store: Store) -> None:
        filled = [
            arg.format(spec=store.spec["id"], transcripts=_transcripts(store)) for arg in args
        ]
        assert main(filled) in (0, 1), filled

    return action


def _journal(store: Store) -> None:
    assert load_journal(store.project, EFFORT) is not None


def _task_detail(store: Store) -> None:
    detail = load_task_detail(store.project, store.task["id"])
    assert {store.run["id"], store.red["id"]} <= {event.id for event in detail.timeline}


def _stored_red(store: Store) -> None:
    assert is_assertion_level_red(store.project.get(store.red["id"], record_type=CHECK_RUN))


def _signature(store: Store) -> None:
    run = read_check_run(store.project.get(store.run["id"], record_type=CHECK_RUN))
    assert not verify_result(run.signed_payload(), b"")


ACTIONS: dict[str, Callable[[Store], None]] = {
    "handoff": _command("handoff"),
    "status": _command("status"),
    "view status": _command("view", "status"),
    "view plan": _command("view", "plan"),
    "view verification": _command("view", "verification"),
    "gate": _command("gate", PHASE),
    "review-brief": _command("review-brief", "--phase", PHASE, "--base", "HEAD"),
    "metrics phases": _command("metrics", "phases"),
    "workflow review": _command(
        "workflow",
        "review",
        PHASE,
        "spec",
        "--artifact",
        "{spec}",
        "--authority",
        "user-approval",
        "--basis",
        "ok",
    ),
    "sessions report": _command("sessions", "report", "--records", "{transcripts}"),
    "journal": _journal,
    "task detail": _task_detail,
    "assertion-red of a stored run": _stored_red,
    "check-run signature": _signature,
}


@pytest.mark.parametrize("name", list(ACTIONS))
def test_only_owners_read_the_three_record_types(
    store: Store, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.chdir(store.root)
    reads = _trace(monkeypatch)

    ACTIONS[name](store)

    assert sorted(reads.direct) == []
    assert reads.owned > 0
