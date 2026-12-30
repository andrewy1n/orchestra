"""Backup files and change-token helpers for the SQLite canon store."""

from __future__ import annotations

import contextlib
import sqlite3
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from orchestra.canon.errors import StoreError, UnmigratedStoreError
from orchestra.canon.sqlite_schema import (
    CHANGE_EPOCH,
    HISTORY_COUNTER,
    UNMIGRATED_MESSAGE,
    BackupConnection,
    DbConnection,
)

_TOKEN_SQL = (
    "SELECT "
    "MAX(CASE WHEN key = 'change_epoch' THEN value END), "
    "MAX(CASE WHEN key = 'change_counter' THEN value END) "
    "FROM meta WHERE key IN ('change_epoch', 'change_counter')"
)


def change_token(connection: DbConnection) -> str:
    row = connection.execute(_TOKEN_SQL).fetchone()
    if row is None or row[0] is None or row[1] is None:
        raise UnmigratedStoreError(UNMIGRATED_MESSAGE)
    # Keep the opaque token at the established 64 hexadecimal characters.
    return f"{row[0]}{int(row[1]):032x}"


def history_mark(connection: DbConnection) -> int:
    """Return the counter of audit-history writes in the current change epoch."""
    row = connection.execute("SELECT value FROM meta WHERE key = ?", (HISTORY_COUNTER,)).fetchone()
    if row is None:
        raise UnmigratedStoreError(UNMIGRATED_MESSAGE)
    return int(row[0])


def history_changed_since(connection: DbConnection, mark: int) -> tuple[str, ...]:
    """Return IDs whose revision rows changed after `mark`, with or without a live record."""
    if not 0 <= mark <= 2**63 - 1:
        raise ValueError("mark must be a SQLite counter value")
    rows = connection.execute(
        "SELECT record_id FROM history_changes WHERE counter > ? ORDER BY record_id",
        (mark,),
    ).fetchall()
    return tuple(str(row[0]) for row in rows)


def rotate_change_epoch(connection: DbConnection) -> None:
    """Replace the change-token epoch. Import and merge call this once."""
    updated = connection.execute(
        "UPDATE meta SET value=? WHERE key=?",
        (uuid.uuid4().hex, CHANGE_EPOCH),
    ).rowcount
    if updated != 1:
        raise UnmigratedStoreError(UNMIGRATED_MESSAGE)


def run_backup(
    connection: DbConnection, data_root: Path, *, keep: int, now: Callable[[], datetime]
) -> str:
    """Copy the database into the backups directory.

    Copying a backup file over the live database restores that file's change
    epoch and counter. A later write increments the counter only, so it can
    repeat a change token already seen for that epoch. ``canon import`` and
    ``canon merge`` write a new epoch; copying a backup file back does not.
    """
    if keep < 1:
        raise StoreError("backup retention must be at least 1")
    directory = data_root / "backups"
    directory.mkdir(parents=True, exist_ok=True)
    destination = _claim_backup_path(directory, now)
    try:
        with contextlib.closing(sqlite3.connect(destination)) as target:
            if not isinstance(connection, BackupConnection):
                raise StoreError("connection has no backup support")
            connection.backup(target)
    except (sqlite3.Error, OSError, StoreError) as exc:
        destination.unlink(missing_ok=True)
        raise StoreError(f"SQLite backup failed: {exc}") from exc
    _prune_backups(directory, keep)
    return str(destination)


def backup_due(data_root: Path, max_age: timedelta, *, now: Callable[[], datetime]) -> bool:
    directory = data_root / "backups"
    backups = [path for path in directory.iterdir() if path.is_file()] if directory.is_dir() else []
    if not backups:
        return True
    newest = max(path.stat().st_mtime for path in backups)
    return now().timestamp() - newest > max_age.total_seconds()


def _backup_sequence(path: Path) -> int:
    head, separator, _rest = path.name.partition("-")
    if separator == "-" and len(head) == 8 and head.isdigit():
        return int(head)
    return 0


def _backup_rank(path: Path) -> tuple[int, str]:
    # Timestamp-only names predate the sequence prefix and sort as older than any sequenced copy.
    return (_backup_sequence(path), path.name)


def _claim_backup_path(directory: Path, now: Callable[[], datetime]) -> Path:
    stamp = now().strftime("%Y%m%dT%H%M%S.%fZ")
    sequence = 1 + max(
        (_backup_sequence(path) for path in directory.glob("*.db")),
        default=0,
    )
    candidate = directory / f"{sequence:08d}-{stamp}-{uuid.uuid4().hex}.db"
    candidate.touch(exist_ok=False)
    return candidate


def _prune_backups(directory: Path, keep: int) -> None:
    ranked = sorted(directory.glob("*.db"), key=_backup_rank, reverse=True)
    for expired in ranked[keep:]:
        expired.unlink(missing_ok=True)
