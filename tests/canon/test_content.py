"""Acceptance tests for atomic Canon content publication."""

from __future__ import annotations

import base64
import hashlib
import json
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from threading import Barrier

import pytest

from orchestra.canon.backend import open_backend
from orchestra.canon.cli import main
from orchestra.canon.config import new_config
from orchestra.canon.content import content_digest
from orchestra.canon.errors import JobWriteError, ReadOnlyStoreError, StaleWriteError, StoreError
from orchestra.canon.project import Project, open_store
from orchestra.canon.query import RecordQuery
from orchestra.canon.sqlite_backend import SqliteBackend
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.validation import ValidationError

DATA = b"\x00\xffimmutable\r\n"
OTHER = b"successor"
SCHEMA: JsonObject = {
    "namespace": "files",
    "version": "1.0.0",
    "types": {
        "file": {
            "purpose": "One file and its metadata",
            "lifecycle": "current",
            "supersede_only": True,
            "fields": {"digest": {"type": "content"}},
        }
    },
}


@pytest.fixture
def store(tmp_path: Path) -> Project:
    path = tmp_path / ".canon"
    backend = open_backend(path)
    backend.init(new_config({"files": "1.0.0"}), {"files": json.dumps(SCHEMA)})
    return open_store(tmp_path, store=path)


def _publish(store: Project, subject: str, data: bytes = DATA) -> Record:
    return store.create(
        record_type="file", subject=subject, payload={"digest": content_digest(data)}, content=data
    )


def _connection(store: Project) -> sqlite3.Connection:
    return sqlite3.connect(store.store_path / "canon.db", isolation_level=None)


def _content_count(store: Project) -> int:
    with closing(_connection(store)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='content'").fetchone() is None:
            return 0
        return len(db.execute("SELECT digest FROM content").fetchall())


def test_existing_store_and_read_only_exact_bytes(store: Project) -> None:
    reader = open_store(store.project_root, store=store.store_path, read_only=True)
    assert reader.validate() == []
    assert reader.records() == []
    digest = content_digest(DATA)
    assert digest == "sha256:" + hashlib.sha256(DATA).hexdigest()
    with pytest.raises(StoreError, match="missing content"):
        reader.read_content(digest)
    with closing(_connection(store)) as db:
        assert db.execute("SELECT 1 FROM sqlite_master WHERE name='content'").fetchone() is None
    record = _publish(store, "sample")
    assert reader.get(record["id"])["payload"] == {"digest": digest}
    assert reader.read_content(digest) == DATA
    assert reader.validate() == []


def test_backup_restores_owner_and_content(store: Project, tmp_path: Path) -> None:
    original = _publish(store, "backup", b"")
    backup = open_backend(store.store_path).backup()
    restored_path = tmp_path / "restored"
    shutil.copytree(
        store.store_path,
        restored_path,
        ignore=shutil.ignore_patterns(
            "canon.db*",
            "backups",
        ),
    )
    shutil.copyfile(backup, restored_path / "canon.db")
    restored = open_store(tmp_path, store=restored_path, read_only=True)
    assert restored.get(original["id"]) == original
    assert restored.read_content(content_digest(b"")) == b""
    assert restored.validate() == []


def test_concurrent_publications_share_one_blob(store: Project) -> None:
    barrier = Barrier(4)

    def publish(subject: str) -> Record:
        barrier.wait(timeout=10)
        return _publish(store, subject)

    with ThreadPoolExecutor(max_workers=4) as pool:
        records = list(pool.map(publish, ["alpha", "beta", "gamma", "delta"]))
    assert len({record["id"] for record in records}) == 4
    assert _content_count(store) == 1
    assert store.read_content(content_digest(DATA)) == DATA
    assert store.validate() == []


def test_missing_mismatched_and_unreferenced_content(store: Project) -> None:
    digest = content_digest(DATA)
    with pytest.raises(StoreError, match="missing content"):
        store.create(record_type="file", subject="missing", payload={"digest": digest})
    with pytest.raises(ValidationError, match="content digest mismatch"):
        store.create(record_type="file", subject="wrong", payload={"digest": digest}, content=OTHER)
    with pytest.raises(ValidationError, match="missing payload field"):
        store.create(record_type="file", subject="no-field", payload={}, content=DATA)
    assert store.records() == []
    assert _content_count(store) == 0


def test_write_failure_rolls_back_first_blob_and_record(store: Project) -> None:
    with closing(_connection(store)) as db:
        db.execute("""
            CREATE TRIGGER reject_file BEFORE INSERT ON records
            BEGIN SELECT RAISE(ABORT, 'reject file'); END
        """)
    token = store.change_token()
    with pytest.raises(StoreError, match="reject file"):
        _publish(store, "first")
    assert store.change_token() == token
    assert store.records() == []
    with closing(_connection(store)) as db:
        assert db.execute("SELECT 1 FROM sqlite_master WHERE name='content'").fetchone() is None


def test_supersede_stale_rolls_back_then_preserves_both_revisions(store: Project) -> None:
    original = _publish(store, "sample")
    token = store.change_token()
    digest = content_digest(OTHER)
    with pytest.raises(StaleWriteError):
        store.supersede(
            original["id"],
            payload={"digest": digest},
            content=OTHER,
            expected_revision="stale",
        )
    assert store.change_token() == token
    assert store.get(original["id"]) == original
    assert _content_count(store) == 1
    successor = store.supersede(
        original["id"],
        payload={"digest": digest},
        content=OTHER,
        expected_revision=original["revision"],
    )["record"]
    assert store.get(original["id"])["payload"] == original["payload"]
    assert store.get(successor["id"])["payload"] == {"digest": digest}
    assert store.read_content(content_digest(DATA)) == DATA
    assert store.read_content(digest) == OTHER


def test_apply_supersede_rolls_back_blob_and_predecessor_on_failed_insert(store: Project) -> None:
    original = _publish(store, "from-apply")
    token = store.change_token()
    history = store.history(original["id"])
    digest = content_digest(OTHER)
    with closing(_connection(store)) as db:
        db.execute("""
            CREATE TRIGGER reject_successor BEFORE INSERT ON records
            WHEN EXISTS (SELECT 1 FROM records WHERE lifecycle_state = 'superseded')
            BEGIN SELECT RAISE(ABORT, 'reject successor'); END
        """)

    (result,) = store.apply(
        [
            {
                "op": "supersede",
                "id": original["id"],
                "expected_revision": original["revision"],
                "payload": {"digest": digest},
                "content_base64": base64.b64encode(OTHER).decode(),
            }
        ]
    )

    assert result["ok"] is False
    assert "reject successor" in result.get("message", "")
    assert store.change_token() == token
    assert store.list("file") == [original]
    assert store.history(original["id"]) == history
    assert store.read_content(content_digest(DATA)) == DATA
    with pytest.raises(StoreError, match="missing content"):
        store.read_content(digest)
    assert store.validate() == []


def _create_operation(data: bytes, digest: str) -> JsonObject:
    return {
        "op": "create",
        "type": "file",
        "subject": "from-apply",
        "payload": {"digest": digest},
        "content_base64": base64.b64encode(data).decode(),
    }


def test_apply_verifies_each_operation_and_snapshot_is_atomic(store: Project) -> None:
    digest = content_digest(DATA)
    valid = _create_operation(DATA, digest)
    invalid = _create_operation(OTHER, digest)
    with pytest.raises(ValidationError, match="digest mismatch"):
        store.apply_at_snapshot([valid, {**invalid, "subject": "bad"}], store.change_token())
    assert store.records() == []
    assert _content_count(store) == 0
    bad, good = store.apply([invalid, valid])
    assert bad["ok"] is False
    assert good["ok"] is True
    new_digest = content_digest(OTHER)
    (result,) = store.apply(
        [
            {
                "op": "supersede",
                "id": store.resolve("file", "from-apply")["id"],
                "payload": {"digest": new_digest},
                "content_base64": base64.b64encode(OTHER).decode(),
            }
        ]
    )
    assert result["ok"] is True
    assert store.read_content(new_digest) == OTHER


@pytest.mark.parametrize("problem", ["missing content", "content digest mismatch"])
def test_validation_and_exact_reads_detect_corruption(store: Project, problem: str) -> None:
    empty = store.validation_snapshot()
    assert store.validate_incremental(empty.token, empty.schemas, empty.history) is not None
    original = _publish(store, "damaged")
    digest = content_digest(DATA)
    baseline = store.validation_snapshot()
    with closing(_connection(store)) as db:
        if problem == "missing content":
            db.execute("DELETE FROM content WHERE digest=?", (digest,))
        else:
            db.execute("UPDATE content SET data=? WHERE digest=?", (OTHER, digest))
            with pytest.raises(StoreError, match=problem):
                _publish(store, "cannot-repair")
            assert store.find("file", "cannot-repair") is None
    assert store.change_token() == baseline.token
    assert store.validate_incremental(baseline.token, baseline.schemas, baseline.history) is None
    assert store.list("file") == [original]
    rows = store.select_records(RecordQuery(record_types=("files:file",)))
    assert [row["id"] for row in rows] == [original["id"]]
    with pytest.raises(StoreError, match=problem):
        store.read_content(digest)
    assert any(original["id"] in error and problem in error for error in store.validate())


def test_metadata_queries_do_not_select_blob_data(
    store: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    record = _publish(store, "metadata")
    connect = SqliteBackend._connect

    def authorize(
        action: int,
        table: str | None,
        column: str | None,
        _database: str | None,
        _trigger: str | None,
    ) -> int:
        if action == sqlite3.SQLITE_READ and table == "content" and column == "data":
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    def connect_without_blobs(backend: SqliteBackend) -> sqlite3.Connection:
        connection = connect(backend)
        assert isinstance(connection, sqlite3.Connection)
        connection.set_authorizer(authorize)
        return connection

    monkeypatch.setattr(SqliteBackend, "_connect", connect_without_blobs)
    assert store.get(record["id"]) == record
    assert store.list("file") == [record]
    rows = store.select_records(RecordQuery(record_types=("files:file",)))
    assert [row["id"] for row in rows] == [record["id"]]
    with pytest.raises(StoreError, match=r"content[.]data"):
        store.read_content(content_digest(DATA))


def test_writer_guards_cover_direct_and_apply(
    store: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = _publish(store, "original")
    token = store.change_token()
    digest = content_digest(OTHER)
    reader = open_store(store.project_root, store=store.store_path, read_only=True)
    with pytest.raises(ReadOnlyStoreError):
        _publish(reader, "readonly", OTHER)
    with pytest.raises(ReadOnlyStoreError):
        reader.apply([_create_operation(OTHER, digest)])
    with pytest.raises(ReadOnlyStoreError):
        reader.supersede(original["id"], payload={"digest": digest}, content=OTHER)
    backend = open_backend(store.store_path)
    monkeypatch.setenv("ORCHESTRA_JOB", "1")
    with pytest.raises(JobWriteError):
        _publish(store, "job", OTHER)
    with pytest.raises(JobWriteError):
        store.apply([_create_operation(OTHER, digest)])
    with pytest.raises(JobWriteError):
        store.supersede(original["id"], payload={"digest": digest}, content=OTHER)
    with pytest.raises(JobWriteError):
        backend.write_content(digest, OTHER)
    assert reader.read_content(content_digest(DATA)) == DATA
    assert reader.change_token() == token
    assert _content_count(store) == 1


def test_cli_publish_and_read_file(
    store: Project,
    tmp_path: Path,
    capsysbinary: pytest.CaptureFixture[bytes],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    args = ["--root", str(store.project_root), "--store", str(store.store_path)]
    file = tmp_path / "sample.bin"
    digest = content_digest(DATA)
    create = [
        "create",
        "--type",
        "file",
        "--subject",
        "cli",
        "--payload",
        json.dumps({"digest": digest}),
        "--content-file",
        str(file),
    ]
    assert main([*args, *create]) != 0
    assert b"cannot read content file" in capsysbinary.readouterr().out
    file.write_bytes(DATA)
    monkeypatch.setenv("ORCHESTRA_JOB", "1")
    assert main([*args, *create]) != 0
    assert b"store writes are refused" in capsysbinary.readouterr().out
    monkeypatch.delenv("ORCHESTRA_JOB")
    assert main([*args, "--read-only", *create]) != 0
    assert b"read_only" in capsysbinary.readouterr().out
    assert store.records() == []
    assert main([*args, *create]) == 0
    capsysbinary.readouterr()
    record_id = store.resolve("file", "cli")["id"]
    assert main([*args, "--read-only", "get", "--id", record_id, "--content-field", "digest"]) == 0
    assert capsysbinary.readouterr().out == DATA
