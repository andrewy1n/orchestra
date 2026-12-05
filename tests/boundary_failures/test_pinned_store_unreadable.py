from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest
from canon_support import make_project, seed_effort

from orchestra.canon.backend import open_backend
from orchestra.canon.errors import StoreError
from orchestra.canon.project import Project

REPO = Path(__file__).resolve().parents[2]
IDEA = ("idea", "another title", "--kind", "deliver")
PLACE = ("place", "alpha", "core")
CHECK = ("check", "--acceptance", "rec-00000000-0000-0000-0000-000000000000")


def _overwrite_with_garbage(database: Path) -> None:
    for path in database.parent.glob("canon.db*"):
        path.unlink()
    database.write_bytes(b"not a database " * 100)


def _corrupt_the_records_table(database: Path) -> None:
    with closing(sqlite3.connect(database)) as connection:
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        size: int = connection.execute("PRAGMA page_size").fetchone()[0]
        root: int = connection.execute(
            "SELECT rootpage FROM sqlite_master WHERE name = 'records'"
        ).fetchone()[0]
    data = bytearray(database.read_bytes())
    data[(root - 1) * size : root * size] = b"\xff" * size
    database.write_bytes(bytes(data))


DAMAGE = [
    pytest.param(_overwrite_with_garbage, "file is not a database", id="not-a-database"),
    pytest.param(
        _corrupt_the_records_table, "database disk image is malformed", id="corrupt-records-table"
    ),
]


@pytest.fixture()
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Project:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    built = make_project(tmp_path / "repo")
    seed_effort(built)
    monkeypatch.setenv("ORCHESTRA_STORE", str(built.project_root))
    return built


def _orchestra(project: Project, args: tuple[str, ...]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", *args],
        capture_output=True,
        text=True,
        cwd=project.project_root,
        env={**os.environ, "PYTHONPATH": str(REPO)},
        check=False,
    )


@pytest.mark.parametrize(("damage", "problem"), DAMAGE)
@pytest.mark.parametrize("args", [IDEA, PLACE], ids=["idea", "place"])
def test_a_pinned_store_with_an_unreadable_database_exits_2_with_a_prefixed_message(
    project: Project, args: tuple[str, ...], damage: Callable[[Path], None], problem: str
) -> None:
    damage(project.store_path / "canon.db")

    result = _orchestra(project, args)

    assert result.returncode == 2, result.stdout + result.stderr
    assert result.stderr.startswith(f"orchestra {args[0]}: store error: "), result.stderr
    assert problem in result.stderr
    assert "Traceback" not in result.stderr
    assert result.stdout == ""


@pytest.mark.parametrize(("damage", "problem"), DAMAGE)
def test_check_keeps_exit_4_for_a_pinned_store_with_an_unreadable_database(
    project: Project, damage: Callable[[Path], None], problem: str
) -> None:
    damage(project.store_path / "canon.db")

    result = _orchestra(project, CHECK)

    assert result.returncode == 4, f"{problem}: {result.stdout}{result.stderr}"
    assert "Traceback" not in result.stderr


def _canon(project: Project, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "orchestra.canon", "--root", str(project.project_root), *args],
        capture_output=True,
        text=True,
        cwd=project.project_root,
        env={**os.environ, "PYTHONPATH": str(REPO)},
        check=False,
    )


def test_canon_backup_and_export_still_work_with_a_corrupt_records_table(
    project: Project, tmp_path: Path
) -> None:
    _corrupt_the_records_table(project.store_path / "canon.db")
    exported = tmp_path / "ops.jsonl"

    backup = _canon(project, "backup")
    export = _canon(project, "export", "--out", str(exported))

    assert backup.returncode == 0, backup.stdout + backup.stderr
    assert export.returncode == 0, export.stdout + export.stderr
    assert exported.read_text(encoding="utf-8")


def test_canon_validate_still_reports_a_corrupt_records_table(project: Project) -> None:
    _corrupt_the_records_table(project.store_path / "canon.db")

    result = _canon(project, "validate")

    assert result.returncode == 1, result.stdout + result.stderr
    assert "database disk image is malformed" in result.stdout
    assert result.stderr == ""


def test_store_path_still_names_a_store_with_a_corrupt_records_table(project: Project) -> None:
    _corrupt_the_records_table(project.store_path / "canon.db")

    result = _orchestra(project, ("store", "path"))

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == str(project.store_path)


def test_a_read_that_fails_after_the_open_raises_a_store_error(project: Project) -> None:
    _corrupt_the_records_table(project.store_path / "canon.db")

    with pytest.raises(StoreError, match="database disk image is malformed"):
        project.records()


def test_a_failed_backup_leaves_no_partial_file(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect = sqlite3.connect

    def refuse_the_destination(
        database: str | Path, timeout: float = 5.0, isolation_level: None = None, uri: bool = False
    ) -> sqlite3.Connection:
        connection = connect(database, timeout=timeout, isolation_level=isolation_level, uri=uri)
        if Path(database).parent.name == "backups":
            connection.close()
        return connection

    monkeypatch.setattr(sqlite3, "connect", refuse_the_destination)

    with pytest.raises(StoreError, match="SQLite backup failed"):
        open_backend(project.store_path).backup()

    assert list((project.store_path / "backups").iterdir()) == []
