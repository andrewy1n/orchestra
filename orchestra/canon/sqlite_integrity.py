"""Store and record integrity checks for the SQLite canon store."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator

from orchestra.canon.content import checked_content
from orchestra.canon.oplog import fold
from orchestra.canon.revision import compute_revision, stored_revision
from orchestra.canon.sqlite_schema import (
    DbConnection,
    is_legacy_refs_version,
    reference_is_indexed,
    reference_rows,
)
from orchestra.canon.types import Record, StoredOp


def check_integrity(
    connection: DbConnection,
    errors: list[str],
    *,
    refs_version: str | None,
    iter_chains: Callable[[], Iterator[tuple[str, list[StoredOp]]]],
    has_live_record: Callable[[str, str], bool],
    validate_key: Callable[[str, str], None],
    record_bucket: Callable[[str], list[str]] | None = None,
    check_content: Callable[[Record], None] | None = None,
) -> None:
    def bucket(record_id: str) -> list[str]:
        return errors if record_bucket is None else record_bucket(record_id)

    for row in connection.execute("PRAGMA integrity_check").fetchall():
        if row[0] != "ok":
            errors.append(f"SQLite integrity: {row[0]}")
    has_content = (
        connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='content'"
        ).fetchone()
        is not None
    )
    if has_content:
        for digest, data in connection.execute("SELECT digest, data FROM content"):
            result = checked_content(digest, data)
            if isinstance(result, str):
                errors.append(result)
    rows = connection.execute("SELECT * FROM records").fetchall()
    records: dict[str, Record] = {}
    live_keys: set[tuple[str, str]] = set()
    for row in rows:
        record_id = row[0]
        record_type = row[1]
        if isinstance(record_id, str) and isinstance(record_type, str):
            live_keys.add((record_id, record_type))
        record = _materialized_record(row, bucket(record_id))
        if record is not None:
            records[row[0]] = record
    _append_record_ref_errors(connection, records, bucket, refs_version)
    for record_id, ops in iter_chains():
        if check_content is not None:
            for op in ops:
                if (snapshot := op.get("record")) is not None:
                    check_content(snapshot)
        if fold(ops) != records.pop(record_id, None):
            bucket(record_id).append(f"{record_id}: materialized record differs from op fold")
    for record_id in records:
        bucket(record_id).append(f"{record_id}: materialized record has no op chain")

    def has_live(record_id: str, record_type: str) -> bool:
        if (record_id, record_type) in live_keys:
            validate_key(record_type, record_id)
            return True
        return has_live_record(record_type, record_id)

    for record_id, revision, text, archived in connection.execute(
        "SELECT * FROM revisions"
    ).fetchall():
        _check_history_row(record_id, revision, text, archived, has_live, errors, check_content)


def _check_history_row(
    record_id: str,
    revision: str,
    text: str,
    archived: int,
    has_live: Callable[[str, str], bool],
    errors: list[str],
    check_content: Callable[[Record], None] | None = None,
) -> None:
    try:
        snapshot: Record = json.loads(text)
        if (
            snapshot.get("id") != record_id
            or snapshot.get("revision") != revision
            or stored_revision(text, snapshot) != revision
        ):
            errors.append(f"{record_id}: history tamper detected")
        if archived and not has_live(record_id, snapshot["record_type"]):
            errors.append(f"{record_id}: history snapshot has no live record")
        if archived and check_content is not None:
            check_content(snapshot)
    except (ValueError, KeyError, TypeError) as exc:
        errors.append(f"{record_id}: malformed history snapshot: {exc}")


def _materialized_record(row: tuple[object, ...], errors: list[str]) -> Record | None:
    record: Record | None = None
    try:
        raw = row[9]
        if not isinstance(raw, (str, bytes, bytearray)):
            raise TypeError(
                f"the JSON object must be str, bytes or bytearray, not {type(raw).__name__}"
            )
        decoded: Record = json.loads(raw)
        record = decoded
        columns = (
            decoded["id"],
            decoded["record_type"],
            decoded["subject"],
            decoded["lifecycle_state"],
            decoded["revision"],
            decoded["recorded_at"],
            json.dumps(decoded.get("payload", {})),
            decoded.get("body", ""),
            json.dumps(decoded.get("relationships", {})),
        )
        revision = (
            stored_revision(raw, decoded) if isinstance(raw, str) else compute_revision(decoded)
        )
        if row[:9] != columns or decoded["revision"] != revision:
            errors.append(f"{row[0]}: materialized record differs from stored content")
    except (ValueError, KeyError, TypeError) as exc:
        errors.append(f"{row[0]}: malformed materialized record: {exc}")
    return record


def check_record_integrity(
    connection: DbConnection,
    record_id: str,
    ops: list[StoredOp],
    errors: list[str],
    *,
    refs_version: str | None,
    validate_key: Callable[[str, str], None],
) -> None:
    row = connection.execute("SELECT * FROM records WHERE record_id=?", (record_id,)).fetchone()
    record = _materialized_record(row, errors) if row is not None else None
    actual = {
        (field, subject)
        for field, subject in connection.execute(
            "SELECT field, subject FROM record_refs WHERE record_id=?", (record_id,)
        ).fetchall()
    }
    history = connection.execute(
        "SELECT * FROM revisions WHERE record_id=?", (record_id,)
    ).fetchall()

    def has_live(key: str, kind: str) -> bool:
        validate_key(kind, key)
        return (
            connection.execute(
                "SELECT 1 FROM records WHERE record_id=? AND record_type=?", (key, kind)
            ).fetchone()
            is not None
        )

    for _, revision, text, archived in history:
        _check_history_row(record_id, revision, text, archived, has_live, errors)
    expected: set[tuple[str, str]] = (
        reference_rows(record.get("payload"), record.get("relationships"))
        if record is not None
        else set()
    )
    _append_ref_error(record_id, expected, actual, errors, refs_version)
    if ops:
        if fold(ops) != record:
            errors.append(f"{record_id}: materialized record differs from op fold")
    elif record is not None:
        errors.append(f"{record_id}: materialized record has no op chain")


def _append_record_ref_errors(
    connection: DbConnection,
    records: dict[str, Record],
    bucket: Callable[[str], list[str]],
    refs_version: str | None,
) -> None:
    stored: dict[str, set[tuple[str, str]]] = {}
    for record_id, field, subject in connection.execute(
        "SELECT record_id, field, subject FROM record_refs"
    ).fetchall():
        stored.setdefault(record_id, set()).add((field, subject))
    for record_id, record in records.items():
        expected = reference_rows(record.get("payload"), record.get("relationships"))
        actual = stored.pop(record_id, set())
        _append_ref_error(record_id, expected, actual, bucket(record_id), refs_version)
    for record_id, actual in sorted(stored.items()):
        _append_ref_error(record_id, set(), actual, bucket(record_id), refs_version)


def _append_ref_error(
    record_id: str,
    expected: set[tuple[str, str]],
    actual: set[tuple[str, str]],
    errors: list[str],
    refs_version: str | None,
) -> None:
    if is_legacy_refs_version(refs_version):
        expected = {row for row in expected if reference_is_indexed(refs_version, row[0])}
        actual = {row for row in actual if reference_is_indexed(refs_version, row[0])}
    if actual != expected:
        errors.append(
            f"{record_id}: record_refs differ from payload "
            f"(missing {sorted(expected - actual)!r}, extra {sorted(actual - expected)!r})"
        )
