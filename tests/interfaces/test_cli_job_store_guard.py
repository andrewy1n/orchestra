"""Every `canon` and `orchestra` command that writes the store refuses inside an agent job."""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
from collections.abc import Callable
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
from canon_support import create, make_project, seed_effort

from orchestra.canon.project import open_store
from tests.interfaces.interfaces_support import invoke
from tests.interfaces.test_cli_exit_codes import (
    GROUPS,
    OBSERVATION,
    Case,
    canon,
    format_text,
    orchestra,
    prepare,
)

Setup = Callable[[Path], None]


@dataclass(frozen=True)
class Write:
    case: Case
    setup: Setup | None = None


def _pinned(name: str) -> Case:
    return next(case for cases in GROUPS.values() for case in cases if case.name == name)


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def _empty_repo(root: Path) -> None:
    _git(root, "init", "-q")


def _older_version(version: str) -> str:
    major, minor, patch = (int(part) for part in version.split("."))
    if patch:
        return f"{major}.{minor}.{patch - 1}"
    if minor:
        return f"{major}.{minor - 1}.0"
    return f"{major - 1}.0.0"


def _stale_snapshot(root: Path) -> None:
    snapshot = root / ".canon" / "schemas" / "score.json"
    text = snapshot.read_text(encoding="utf-8")
    document = json.loads(text)
    if not isinstance(document, dict):
        raise AssertionError(document)
    version = document.get("version")
    if not isinstance(version, str):
        raise AssertionError(version)
    needle = f'"version": "{version}"'
    if needle not in text:
        raise AssertionError(needle)
    snapshot.write_text(
        text.replace(needle, f'"version": "{_older_version(version)}"', 1),
        encoding="utf-8",
    )


def _without_composer(root: Path) -> None:
    _empty_repo(root)
    initialized = invoke("canon", ["init", "--schemas", "score"], root)
    assert initialized.code == 0, initialized.out


def _import_source(root: Path) -> None:
    source = make_project(root / "source")
    seed_effort(source)
    exported = invoke("canon", ["export", "--out", str(root / "ops.jsonl")], source.project_root)
    assert exported.code == 0, exported.out
    target = root / "target"
    shutil.copytree(source.project_root, target)
    for database in (target / ".canon").glob("canon.db*"):
        database.unlink()


def _merge_source(root: Path) -> None:
    source = make_project(root.parent / f"{root.name}-source")
    create(source, "score:effort", "merged", {"goal": "g", "kind": "deliver"})


def _legacy_suite_run(root: Path) -> None:
    create(
        open_store(root),
        "tuner:check-run",
        "p1-tier2",
        {
            "phase": "p1",
            "criterion_id": "p1-tier2",
            "method": "check",
            "effort": "alpha",
            "revision": _git(root, "rev-parse", "HEAD"),
            "result": "fail",
            "evidence_kind": "integration",
            "runner": "orchestra",
            "signed_by": "",
        },
        "suite log",
    )


def _uncommitted_task_work(root: Path) -> None:
    tree = root / ".worktrees" / "p1--a"
    assert tree.is_dir()
    (tree / "pending.txt").write_text("pending\n", encoding="utf-8")


EFFORT_PAYLOAD = '{"goal": "g", "kind": "deliver"}'
APPLY_CREATE = json.dumps(
    {
        "op": "create",
        "type": "score:effort",
        "subject": "zed",
        "payload": json.loads(EFFORT_PAYLOAD),
    }
)

CANON_WRITES = [
    Write(canon("init", "bare", 1, "init", "--schemas", "score"), _empty_repo),
    Write(_pinned("create_success")),
    Write(
        canon(
            "update",
            "fresh",
            1,
            "update",
            "--type",
            "score:work-item",
            "--subject",
            "a",
            "--transition",
            "in_progress",
        )
    ),
    Write(
        canon(
            "supersede",
            "fresh",
            1,
            "supersede",
            "--type",
            "score:effort",
            "--subject",
            "alpha",
            "-p",
            "goal=new",
        )
    ),
    Write(
        canon(
            "correct",
            "fresh",
            1,
            "correct",
            "--type",
            "tuner:evidence-observation",
            "--subject",
            "obs",
            "-p",
            "result=fail",
            before=(OBSERVATION,),
        )
    ),
    Write(canon("apply", "fresh", 1, "apply", stdin=APPLY_CREATE)),
    Write(_pinned("backup_success")),
    Write(
        canon("import", "bare", 1, "--root", "{root}/target", "import", "{root}/ops.jsonl"),
        _import_source,
    ),
    Write(canon("merge", "fresh", 1, "merge", "{root}-source/.canon"), _merge_source),
    Write(canon("schemas_sync", "fresh", 1, "schemas", "sync"), _stale_snapshot),
    Write(canon("schemas_add", "bare", 1, "schemas", "add", "composer"), _without_composer),
]

ORCHESTRA_WRITES = [
    Write(
        orchestra(
            "store_run_create",
            "fresh",
            2,
            "store",
            "run",
            "--",
            "create",
            "--type",
            "score:effort",
            "--subject",
            "zed",
            "--payload",
            EFFORT_PAYLOAD,
        )
    ),
    Write(
        orchestra("store_run_apply", "fresh", 2, "store", "run", "--", "apply", stdin=APPLY_CREATE)
    ),
    Write(orchestra("store_ensure", "bare", 2, "store", "ensure"), _empty_repo),
    Write(
        orchestra("store_recover_evidence", "fresh", 2, "store", "recover-evidence", "--apply"),
        _legacy_suite_run,
    ),
    Write(_pinned("effort_autonomy_change_success")),
    Write(_pinned("idea_success")),
    Write(_pinned("place_success")),
    Write(_pinned("wave_start_success")),
    Write(_pinned("wave_resolve_blueprint_success")),
    Write(_pinned("task_land_success"), _uncommitted_task_work),
    Write(_pinned("task_land_blueprint_success")),
    Write(_pinned("land_success")),
    Write(_pinned("land_blueprint_success")),
    Write(_pinned("merge_evidence_success")),
    Write(_pinned("close_phase_success")),
    Write(_pinned("close_all_landed_success")),
    Write(_pinned("repair_end_success")),
    Write(_pinned("levels_collect_success")),
    Write(_pinned("levels_record_success")),
    Write(_pinned("levels_quarantine_success")),
    Write(_pinned("levels_tune_success")),
    Write(_pinned("verify_verdict_missing_claim_records")),
    Write(_pinned("verify_audit_records_observation")),
    Write(_pinned("verify_bind_success")),
    Write(_pinned("verify_unbind_success")),
    Write(_pinned("verify_ingest_success")),
    Write(_pinned("deliver_run_ready")),
]

WRITES = [
    pytest.param(write, id=f"{write.case.tool}-{write.case.name}")
    for write in (*CANON_WRITES, *ORCHESTRA_WRITES)
]


def _store_state(root: Path) -> dict[str, object]:
    state: dict[str, object] = {}
    for directory in root.parent.glob(f"{root.name}*"):
        for path in sorted(directory.rglob("*")):
            if ".canon" not in path.parts or ".worktrees" in path.parts or not path.is_file():
                continue
            if path.name == "canon.db":
                with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)) as database:
                    state[str(path)] = list(database.iterdump())
            elif not path.name.startswith("canon.db-"):
                state[str(path)] = path.read_bytes()
    return state


def _git_state(root: Path) -> dict[str, str]:
    state: dict[str, str] = {}
    for directory in root.parent.glob(f"{root.name}*"):
        for marker in sorted(directory.rglob("HEAD")):
            git_dir = marker.parent
            if not (git_dir / "objects").is_dir():
                continue
            state[str(git_dir)] = "\n".join(
                _git(git_dir, *args)
                for args in (
                    ("symbolic-ref", "--quiet", "HEAD"),
                    ("for-each-ref",),
                    ("worktree", "list", "--porcelain"),
                )
            )
    return state


def _arrange(
    write: Write, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, list[str]]:
    case = write.case
    fixture = "bare_dir" if case.world == "bare" else f"{case.world}_world"
    root = request.getfixturevalue(fixture)
    assert isinstance(root, Path)
    if write.setup is not None:
        write.setup(root)
    prepare(case, root, monkeypatch)
    return root, [format_text(part, root) for part in case.argv]


@pytest.mark.parametrize("write", WRITES)
def test_a_job_cannot_write_the_store(
    write: Write, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, argv = _arrange(write, request, monkeypatch)
    before = _store_state(root), _git_state(root)

    monkeypatch.setenv("ORCHESTRA_JOB", "1")
    result = invoke(write.case.tool, argv, root, write.case.stdin)

    assert result.code != 0, (result.out, result.err)
    assert "inside an agent job" in result.out + result.err
    assert (_store_state(root), _git_state(root)) == before


@pytest.mark.parametrize("write", WRITES)
def test_the_same_command_writes_the_store_outside_a_job(
    write: Write, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    root, argv = _arrange(write, request, monkeypatch)
    before = _store_state(root)

    result = invoke(write.case.tool, argv, root, write.case.stdin)

    assert _store_state(root) != before, (result.code, result.out, result.err)


READS = (
    "validate_success",
    "list_success",
    "export_success",
    "schemas_show_success",
    "store_path_success",
    "store_scan_success",
    "store_run_list_success",
    "store_recover_evidence_success",
    "store_ensure_idempotent",
    "handoff_success",
    "view_plan_success",
    "brief_success",
    "status_success",
    "verify_trail_success",
    "levels_run_success",
)


@pytest.mark.parametrize("name", READS)
def test_a_job_can_read_the_store(
    name: str, request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    case = replace(_pinned(name), world="fresh")
    root, argv = _arrange(Write(case), request, monkeypatch)
    before = _store_state(root)

    monkeypatch.setenv("ORCHESTRA_JOB", "1")
    result = invoke(case.tool, argv, root, case.stdin)

    assert result.code == 0, (result.out, result.err)
    assert _store_state(root) == before


def test_a_job_read_does_not_create_a_missing_database(
    fresh_world: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for database in (fresh_world / ".canon").glob("canon.db*"):
        database.unlink()
    monkeypatch.setenv("ORCHESTRA_JOB", "1")

    result = invoke("canon", ["list"], fresh_world)

    assert result.code != 0, result.out
    assert not (fresh_world / ".canon" / "canon.db").exists()


def test_a_job_read_leaves_an_existing_database_untouched(
    fresh_world: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = fresh_world / ".canon" / "canon.db"
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA journal_mode=DELETE")
    before = database.read_bytes()
    monkeypatch.setenv("ORCHESTRA_JOB", "1")

    result = invoke("canon", ["list"], fresh_world)

    assert result.code == 0, (result.out, result.err)
    assert database.read_bytes() == before
