from __future__ import annotations

import ast
import importlib.util
import itertools
import re
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.phases.progress.phase_progress import phase_counts

REPO_ROOT = Path(__file__).resolve().parents[2]
GUARDED_ROOTS = ("orchestra", "dashboard")

_CLOCK = itertools.count()


def _python_files(roots: tuple[str, ...] = GUARDED_ROOTS) -> Iterator[Path]:
    for root in roots:
        yield from sorted((REPO_ROOT / root).rglob("*.py"))


def _module_name(path: Path) -> str:
    parts = list(path.relative_to(REPO_ROOT).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def imported_modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    package = _module_name(path).split(".")
    if path.name != "__init__.py":
        package = package[:-1]
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[: len(package) - node.level + 1]
                module = ".".join([*base, *([node.module] if node.module else [])])
            else:
                module = node.module or ""
            found.add(module)
            found.update(f"{module}.{alias.name}" for alias in node.names)
    return found


def importers_of(module: str, roots: tuple[str, ...] = GUARDED_ROOTS) -> list[str]:
    return [
        str(path.relative_to(REPO_ROOT))
        for path in _python_files(roots)
        if module in imported_modules(path)
    ]


def test_derive_removed_module_is_gone() -> None:
    assert importlib.util.find_spec("orchestra.derive") is None


def test_derive_removed_has_no_importers() -> None:
    assert importers_of("orchestra.derive") == []


def _work_item(subject: str, phase: str, state: str) -> Record:
    n = next(_CLOCK)
    payload: JsonObject = {"title": subject, "assignee": "", "effort": "e", "phase": phase}
    return {
        "id": f"<score:work-item:{subject}-{n}>",
        "record_type": "score:work-item",
        "subject": subject,
        "payload": payload,
        "lifecycle_state": state,
        "relationships": {},
        "revision": f"r{n}",
        "recorded_at": f"2026-11-01T00:00:{n:02d}Z",
    }


def _progress(
    records: list[Record], phase: str
) -> tuple[dict[str, int], int, int, tuple[str, ...]]:
    progress = phase_counts(records, phase)
    return progress.counts, progress.done, progress.total, progress.in_progress


_PHASE_CASES: dict[
    str, tuple[list[tuple[str, str, str]], tuple[int, int, int, tuple[str, ...]]]
] = {
    "no_items": ([], (0, 0, 0, ())),
    "all_planned": (
        [("a", "p", "planned"), ("b", "p", "planned")],
        (2, 0, 0, ()),
    ),
    "mixed": (
        [
            ("a", "p", "planned"),
            ("b", "p", "in_progress"),
            ("c", "p", "done"),
            ("d", "p", "done"),
        ],
        (1, 1, 2, ("b",)),
    ),
    "all_done": (
        [("a", "p", "done"), ("b", "p", "done")],
        (0, 0, 2, ()),
    ),
    "withdrawn_excluded": (
        [
            ("a", "p", "in_progress"),
            ("b", "p", "withdrawn"),
            ("c", "p", "done"),
        ],
        (0, 1, 1, ("a",)),
    ),
    "other_phase_excluded": (
        [("a", "p", "in_progress"), ("x", "q", "done"), ("y", "q", "planned")],
        (0, 1, 0, ("a",)),
    ),
}


@pytest.mark.parametrize("case", sorted(_PHASE_CASES))
def test_phase_progress_agrees(case: str) -> None:
    items, (planned, in_progress, done, active) = _PHASE_CASES[case]
    records = [_work_item(*item) for item in items]
    counts, got_done, total, got_active = _progress(records, "p")
    assert counts == {"planned": planned, "in_progress": in_progress, "done": done}
    assert got_done == done
    assert total == planned + in_progress + done
    assert got_active == active


VIEWS_RENDER = REPO_ROOT / "orchestra" / "views" / "render.py"

VIEWS_RENDER_DECIDERS = (
    "_executor_bits",
    "_assignment_bits",
    "_brief_in_scope",
    "_brief_acceptance_in_scope",
    "_orientation",
)

VIEWS_RENDER_MERGED = (
    "_executor_task",
    "_requirement_lines",
    "_body_sections",
    "_string_list",
)

VIEWS_RENDER_ALLOWLIST: dict[str, str] = {}


def _reads_raw_payload(node: ast.AST) -> bool:
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Name) and func.id == "record_payload":
            return True
        if isinstance(func, ast.Attribute) and func.attr == "get":
            return any(
                isinstance(arg, ast.Constant) and arg.value == "payload" for arg in node.args[:1]
            )
    if isinstance(node, ast.Subscript):
        key = node.slice
        return isinstance(key, ast.Constant) and key.value == "payload"
    return False


def raw_payload_readers(path: Path, names: tuple[str, ...]) -> dict[str, list[int]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    wanted = set(names)
    found: dict[str, list[int]] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in wanted:
            lines = sorted(
                inner.lineno
                for inner in ast.walk(node)
                if isinstance(inner, (ast.Call, ast.Subscript)) and _reads_raw_payload(inner)
            )
            found[node.name] = lines
    return found


def test_raw_payload_readers_detects_each_read_form(tmp_path: Path) -> None:
    source = tmp_path / "sample.py"
    source.write_text(
        "def via_call(r):\n    return record_payload(r)\n"
        "def via_subscript(r):\n    return r['payload']\n"
        "def via_get(r):\n    return r.get('payload')\n"
        "def clean(r):\n    return r.get('subject')\n",
        encoding="utf-8",
    )
    found = raw_payload_readers(source, ("via_call", "via_subscript", "via_get", "clean"))
    assert {name: bool(lines) for name, lines in found.items()} == {
        "via_call": True,
        "via_subscript": True,
        "via_get": True,
        "clean": False,
    }


def test_views_render_deciders_exist() -> None:
    found = raw_payload_readers(VIEWS_RENDER, VIEWS_RENDER_DECIDERS)
    assert sorted(found) == sorted(VIEWS_RENDER_DECIDERS)


def test_views_render_merged_helpers_are_gone() -> None:
    assert raw_payload_readers(VIEWS_RENDER, VIEWS_RENDER_MERGED) == {}


def test_views_render_deciders_do_not_read_raw_payloads() -> None:
    found = raw_payload_readers(VIEWS_RENDER, VIEWS_RENDER_DECIDERS)
    offenders = {
        name: lines for name, lines in found.items() if lines and name not in VIEWS_RENDER_ALLOWLIST
    }
    assert offenders == {}


def test_views_render_allowlist_only_names_current_raw_readers() -> None:
    found = raw_payload_readers(VIEWS_RENDER, tuple(VIEWS_RENDER_ALLOWLIST))
    stale = sorted(name for name in VIEWS_RENDER_ALLOWLIST if not found.get(name))
    assert stale == []


READ_MODEL = REPO_ROOT / "orchestra" / "views" / "read"

DASHBOARD_TASK_DECIDERS: dict[str, tuple[str, ...]] = {
    "task.py": (
        "check_from",
        "latest_checks",
        "configured_executor_settings",
        "_assigned_at",
        "_task_assignments",
        "_last_record_at",
        "belongs",
        "task_rows",
    ),
    "records.py": ("records_by_effort",),
}

DASHBOARD_TASK_MERGED: dict[str, tuple[str, ...]] = {
    "records.py": ("section", "items_from_value"),
}

DASHBOARD_TASK_ALLOWLIST: dict[tuple[str, str], str] = {}

_DASHBOARD_TASK_DECIDER_IDS = sorted(
    (module, name) for module, names in DASHBOARD_TASK_DECIDERS.items() for name in names
)


@pytest.mark.parametrize(
    ("module", "name"),
    _DASHBOARD_TASK_DECIDER_IDS,
    ids=[f"dashboard_task-{module}-{name}" for module, name in _DASHBOARD_TASK_DECIDER_IDS],
)
def test_dashboard_task_decider_does_not_read_raw_payload(module: str, name: str) -> None:
    found = raw_payload_readers(READ_MODEL / module, (name,))
    assert name in found
    if (module, name) in DASHBOARD_TASK_ALLOWLIST:
        return
    assert found[name] == []


@pytest.mark.parametrize("module", sorted(DASHBOARD_TASK_MERGED))
def test_dashboard_task_merged_helpers_are_gone(module: str) -> None:
    assert raw_payload_readers(READ_MODEL / module, DASHBOARD_TASK_MERGED[module]) == {}


def test_dashboard_task_allowlist_only_names_current_raw_readers() -> None:
    stale = [
        key
        for key in sorted(DASHBOARD_TASK_ALLOWLIST)
        if not raw_payload_readers(READ_MODEL / key[0], (key[1],)).get(key[1])
    ]
    assert stale == []


DASHBOARD_PHASE_ROWS_DECIDERS: dict[str, tuple[str, ...]] = {
    "phase.py": ("phase_rows", "milestone_rows"),
}

DASHBOARD_PHASE_ROWS_MERGED: dict[str, tuple[str, ...]] = {
    "phase.py": (
        "_milestone_state",
        "_awaits_signoff",
        "phase_elapsed",
        "suite_status_label",
        "_suite_runs_by_name",
        "_suite_label_text",
        "_indexed_suite_label",
        "_short_revision",
    ),
}

DASHBOARD_PHASE_ROWS_ALLOWLIST: dict[tuple[str, str], str] = {}

_DASHBOARD_PHASE_ROWS_DECIDER_IDS = sorted(
    (module, name) for module, names in DASHBOARD_PHASE_ROWS_DECIDERS.items() for name in names
)


@pytest.mark.parametrize(
    ("module", "name"),
    _DASHBOARD_PHASE_ROWS_DECIDER_IDS,
    ids=[
        f"dashboard_phase_rows-{module}-{name}"
        for module, name in _DASHBOARD_PHASE_ROWS_DECIDER_IDS
    ],
)
def test_dashboard_phase_rows_decider_exists(module: str, name: str) -> None:
    assert name in raw_payload_readers(READ_MODEL / module, (name,))


@pytest.mark.parametrize(
    ("module", "name"),
    _DASHBOARD_PHASE_ROWS_DECIDER_IDS,
    ids=[
        f"dashboard_phase_rows-{module}-{name}"
        for module, name in _DASHBOARD_PHASE_ROWS_DECIDER_IDS
    ],
)
def test_dashboard_phase_rows_decider_does_not_read_raw_payload(module: str, name: str) -> None:
    found = raw_payload_readers(READ_MODEL / module, (name,))
    assert name in found
    if (module, name) in DASHBOARD_PHASE_ROWS_ALLOWLIST:
        return
    assert found[name] == []


@pytest.mark.parametrize("module", sorted(DASHBOARD_PHASE_ROWS_MERGED))
def test_dashboard_phase_rows_merged_helpers_are_gone(module: str) -> None:
    found = raw_payload_readers(READ_MODEL / module, DASHBOARD_PHASE_ROWS_MERGED[module])
    assert found == {}


def test_dashboard_phase_rows_allowlist_only_names_current_raw_readers() -> None:
    stale = [
        key
        for key in sorted(DASHBOARD_PHASE_ROWS_ALLOWLIST)
        if not raw_payload_readers(READ_MODEL / key[0], (key[1],)).get(key[1])
    ]
    assert stale == []


DASHBOARD_PHASE_EVIDENCE_DECIDERS: dict[str, tuple[str, ...]] = {
    "phase.py": ("phase_evidence", "light_specification", "evidence_records_by_phase"),
}

DASHBOARD_PHASE_EVIDENCE_MERGED: dict[str, tuple[str, ...]] = {
    "phase.py": (
        "_requirement_texts",
        "_requirement_view",
        "_derivation_pool",
        "_release_ready",
        "latest_assessment_map",
        "_tasks_by_requirement",
        "_traced_records",
        "_for_phase",
    ),
}

DASHBOARD_PHASE_EVIDENCE_ALLOWLIST: dict[tuple[str, str], str] = {}

_DASHBOARD_PHASE_EVIDENCE_DECIDER_IDS = sorted(
    (module, name) for module, names in DASHBOARD_PHASE_EVIDENCE_DECIDERS.items() for name in names
)


@pytest.mark.parametrize(
    ("module", "name"),
    _DASHBOARD_PHASE_EVIDENCE_DECIDER_IDS,
    ids=[
        f"dashboard_phase_evidence-{module}-{name}"
        for module, name in _DASHBOARD_PHASE_EVIDENCE_DECIDER_IDS
    ],
)
def test_dashboard_phase_evidence_decider_exists(module: str, name: str) -> None:
    assert name in raw_payload_readers(READ_MODEL / module, (name,))


@pytest.mark.parametrize(
    ("module", "name"),
    _DASHBOARD_PHASE_EVIDENCE_DECIDER_IDS,
    ids=[
        f"dashboard_phase_evidence-{module}-{name}"
        for module, name in _DASHBOARD_PHASE_EVIDENCE_DECIDER_IDS
    ],
)
def test_dashboard_phase_evidence_decider_does_not_read_raw_payload(module: str, name: str) -> None:
    found = raw_payload_readers(READ_MODEL / module, (name,))
    assert name in found
    if (module, name) in DASHBOARD_PHASE_EVIDENCE_ALLOWLIST:
        return
    assert found[name] == []


@pytest.mark.parametrize("module", sorted(DASHBOARD_PHASE_EVIDENCE_MERGED))
def test_dashboard_phase_evidence_merged_helpers_are_gone(module: str) -> None:
    found = raw_payload_readers(READ_MODEL / module, DASHBOARD_PHASE_EVIDENCE_MERGED[module])
    assert found == {}


def test_dashboard_phase_evidence_allowlist_only_names_current_raw_readers() -> None:
    stale = [
        key
        for key in sorted(DASHBOARD_PHASE_EVIDENCE_ALLOWLIST)
        if not raw_payload_readers(READ_MODEL / key[0], (key[1],)).get(key[1])
    ]
    assert stale == []


DASHBOARD_SNAPSHOT_DECIDERS: dict[str, tuple[str, ...]] = {
    "snapshot.py": (
        "progress_needs",
        "_backlog_items",
        "_activity",
        "_max_check_stamp_by_phase",
        "_phase_updated_at",
        "_work_item_stamps",
    ),
}

DASHBOARD_SNAPSHOT_MERGED: dict[str, tuple[str, ...]] = {
    "snapshot.py": (
        "_structured_phases",
        "_light_phases",
        "_assessment_summary",
        "_live",
        "_task_for",
        "_check_stamps",
        "_owns_against_live",
        "_prefixed_owner",
        "_effort_matches",
        "_earliest_by_subject",
    ),
}

DASHBOARD_SNAPSHOT_ALLOWLIST: dict[tuple[str, str], str] = {
    ("snapshot.py", "_phase_updated_at"): "check-ownership owns them",
    ("snapshot.py", "_work_item_stamps"): "check-ownership owns them",
}

_DASHBOARD_SNAPSHOT_DECIDER_IDS = sorted(
    (module, name) for module, names in DASHBOARD_SNAPSHOT_DECIDERS.items() for name in names
)


@pytest.mark.parametrize(
    ("module", "name"),
    _DASHBOARD_SNAPSHOT_DECIDER_IDS,
    ids=[f"dashboard_snapshot-{module}-{name}" for module, name in _DASHBOARD_SNAPSHOT_DECIDER_IDS],
)
def test_dashboard_snapshot_decider_exists(module: str, name: str) -> None:
    assert name in raw_payload_readers(READ_MODEL / module, (name,))


@pytest.mark.parametrize(
    ("module", "name"),
    _DASHBOARD_SNAPSHOT_DECIDER_IDS,
    ids=[f"dashboard_snapshot-{module}-{name}" for module, name in _DASHBOARD_SNAPSHOT_DECIDER_IDS],
)
def test_dashboard_snapshot_decider_does_not_read_raw_payload(module: str, name: str) -> None:
    found = raw_payload_readers(READ_MODEL / module, (name,))
    assert name in found
    if (module, name) in DASHBOARD_SNAPSHOT_ALLOWLIST:
        return
    assert found[name] == []


@pytest.mark.parametrize("module", sorted(DASHBOARD_SNAPSHOT_MERGED))
def test_dashboard_snapshot_merged_helpers_are_gone(module: str) -> None:
    found = raw_payload_readers(READ_MODEL / module, DASHBOARD_SNAPSHOT_MERGED[module])
    assert found == {}


def test_dashboard_snapshot_allowlist_only_names_current_raw_readers() -> None:
    stale = [
        key
        for key in sorted(DASHBOARD_SNAPSHOT_ALLOWLIST)
        if not raw_payload_readers(READ_MODEL / key[0], (key[1],)).get(key[1])
    ]
    assert stale == []


def test_snapshot_delegates_check_owner_matching() -> None:
    tree = ast.parse((READ_MODEL / "snapshot.py").read_text(encoding="utf-8"))
    batch = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_max_check_stamp_by_phase"
    )
    calls = [node for node in ast.walk(batch) if isinstance(node, ast.Call)]
    assert any(
        isinstance(call.func, ast.Name) and call.func.id == "subject_owners" for call in calls
    )
    assert not [
        call.lineno
        for call in calls
        if (isinstance(call.func, ast.Name) and call.func.id == "len")
        or (
            isinstance(call.func, ast.Attribute)
            and call.func.attr in {"split", "rsplit", "partition", "rpartition", "startswith"}
        )
    ]


INTERFACE_GLOBS = (
    "orchestra/cli.py",
    "orchestra/*/cli*.py",
    "orchestra/conductor/cli/*.py",
    "orchestra/views/*.py",
    "orchestra/views/read/*.py",
    "orchestra/stage/*.py",
    "dashboard/backend/**/*.py",
)
RECORD_TYPE_LITERAL = re.compile(
    r"^(score|conductor|tuner|composer|canon|stage|sessions|metrics):[a-z][a-z-]*$"
)

RAW_PAYLOAD_ALLOWLIST: dict[tuple[str, str], str] = {
    (
        "orchestra/views/read/snapshot.py",
        name,
    ): "check-stamp code stays until check-ownership owns it"
    for name in ("_phase_updated_at", "_work_item_stamps")
}


def interface_modules() -> list[Path]:
    found: set[Path] = set()
    for pattern in INTERFACE_GLOBS:
        found.update(path for path in REPO_ROOT.glob(pattern) if path.is_file())
    return sorted(found)


def _raw_payload_hits(node: ast.AST) -> list[tuple[int, str]]:
    hits: list[tuple[int, str]] = []
    for inner in ast.walk(node):
        if isinstance(inner, (ast.Call, ast.Subscript)) and _reads_raw_payload(inner):
            hits.append((inner.lineno, "payload"))
        elif (
            isinstance(inner, ast.Constant)
            and isinstance(inner.value, str)
            and RECORD_TYPE_LITERAL.match(inner.value)
        ):
            hits.append((inner.lineno, inner.value))
    return hits


def raw_payload_offenders(path: Path) -> dict[tuple[str, str], list[tuple[int, str]]]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    relative = path.relative_to(REPO_ROOT).as_posix()
    found: dict[tuple[str, str], list[tuple[int, str]]] = {}

    def add(scope: str, node: ast.AST) -> None:
        hits = _raw_payload_hits(node)
        if hits:
            found.setdefault((relative, scope), []).extend(hits)

    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            add(stmt.name, stmt)
        elif isinstance(stmt, ast.ClassDef):
            for member in stmt.body:
                if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    add(f"{stmt.name}.{member.name}", member)
                else:
                    add(f"{stmt.name}.<class>", member)
        else:
            add("<module>", stmt)
    return found


def all_raw_payload_offenders() -> dict[tuple[str, str], list[tuple[int, str]]]:
    merged: dict[tuple[str, str], list[tuple[int, str]]] = {}
    for path in interface_modules():
        merged.update(raw_payload_offenders(path))
    return merged


def test_raw_payload_scan_covers_every_interface_group() -> None:
    relative = {path.relative_to(REPO_ROOT).as_posix() for path in interface_modules()}
    for expected in (
        "orchestra/cli.py",
        "orchestra/tuner/cli.py",
        "orchestra/conductor/cli/repair_commands.py",
        "orchestra/views/render.py",
        "orchestra/stage/hooks.py",
        "orchestra/views/read/snapshot.py",
        "dashboard/backend/server/service.py",
    ):
        assert expected in relative


def test_raw_payload_scan_detects_payload_reads_and_type_literals(tmp_path: Path) -> None:
    source = tmp_path / "sample.py"
    source.write_text(
        "def a(r):\n    return record_payload(r)\n"
        "def b(r):\n    return r['payload']\n"
        "def c(r):\n    return r.get('payload')\n"
        "def d(r):\n    return r == 'score:work-item'\n"
        "def e(r):\n    return r.get('subject')\n",
        encoding="utf-8",
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sys.modules[__name__], "REPO_ROOT", tmp_path)
        found = raw_payload_offenders(source)
    assert sorted(scope for _, scope in found) == ["a", "b", "c", "d"]


def test_raw_payload_interfaces_read_no_payload_outside_allowlist() -> None:
    offenders = {
        key: hits
        for key, hits in all_raw_payload_offenders().items()
        if key not in RAW_PAYLOAD_ALLOWLIST
    }
    assert offenders == {}


def test_raw_payload_allowlist_only_names_current_offenders() -> None:
    current = all_raw_payload_offenders()
    stale = sorted(key for key in RAW_PAYLOAD_ALLOWLIST if key not in current)
    assert stale == []
