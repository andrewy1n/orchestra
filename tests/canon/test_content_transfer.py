"""Acceptance tests for content carried through backup, transfer and merge."""

from __future__ import annotations

import base64
import io
import json
import shutil
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path

import pytest

from orchestra.canon.backend import open_backend
from orchestra.canon.cli import main
from orchestra.canon.config import new_config
from orchestra.canon.content import content_digest
from orchestra.canon.errors import StoreError
from orchestra.canon.merge import MergeError, merge_store
from orchestra.canon.modules import InstalledModule
from orchestra.canon.project import Project, open_store
from orchestra.canon.revision import with_revision
from orchestra.canon.schema import SchemaSet
from orchestra.canon.sync import sync_store
from orchestra.canon.transfer import export_ops, import_ops
from orchestra.canon.types import JsonObject, Record

DATA = b"\x00\xffimmutable\r\n"
OTHER = b"successor"
SHARED = b"shared-bytes"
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
NOTES: JsonObject = {
    "namespace": "notes",
    "version": "1.0.0",
    "types": {
        "note": {
            "purpose": "A record-only note",
            "lifecycle": "current",
            "fields": {"title": {"type": "string"}},
        }
    },
}


def _open_files(root: Path) -> Project:
    path = root / ".canon"
    backend = open_backend(path)
    backend.init(new_config({"files": "1.0.0"}), {"files": json.dumps(SCHEMA)})
    return open_store(root, store=path)


def _open_notes(root: Path) -> Project:
    path = root / ".canon"
    backend = open_backend(path)
    backend.init(new_config({"notes": "1.0.0"}), {"notes": json.dumps(NOTES)})
    return open_store(root, store=path)


@pytest.fixture
def store(tmp_path: Path) -> Project:
    return _open_files(tmp_path / "source")


def _publish(store: Project, subject: str, data: bytes = DATA) -> Record:
    return store.create(
        record_type="file", subject=subject, payload={"digest": content_digest(data)}, content=data
    )


def _history(store: Project) -> tuple[Record, Record]:
    original = _publish(store, "sample")
    successor = store.supersede(
        original["id"],
        payload={"digest": content_digest(OTHER)},
        content=OTHER,
        expected_revision=original["revision"],
    )["record"]
    return original, successor


def _assert_history(store: Project, original: Record, successor: Record) -> None:
    restored_original = store.get(original["id"])
    restored_successor = store.get(successor["id"])
    assert restored_original["payload"] == original["payload"]
    assert restored_successor["payload"] == successor["payload"]
    assert store.read_content(content_digest(DATA)) == DATA
    assert store.read_content(content_digest(OTHER)) == OTHER
    assert store.validate() == []


def _content_count(store: Project) -> int:
    with closing(sqlite3.connect(store.store_path / "canon.db", isolation_level=None)) as db:
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='content'").fetchone() is None:
            return 0
        return len(db.execute("SELECT digest FROM content").fetchall())


def _export(store: Project) -> str:
    stream = io.StringIO()
    export_ops(open_backend(store.store_path), stream)
    return stream.getvalue()


def _restore_backup(store: Project, backup: str, destination: Path) -> Project:
    destination.mkdir()
    restored_path = destination / ".canon"
    shutil.copytree(
        store.store_path,
        restored_path,
        ignore=shutil.ignore_patterns("canon.db*", "backups"),
    )
    shutil.copyfile(backup, restored_path / "canon.db")
    return open_store(destination, store=restored_path, read_only=True)


def _installed(schema: JsonObject) -> dict[str, InstalledModule]:
    namespace = schema["namespace"]
    version = schema["version"]
    assert isinstance(namespace, str)
    assert isinstance(version, str)
    text = json.dumps(schema)
    return {namespace: InstalledModule(namespace, version, "test", text, schema)}


def _schemas(store: Project) -> SchemaSet:
    backend = open_backend(store.store_path)
    return SchemaSet.load(backend, backend.load_config())


def test_export_import_keeps_current_and_historical_bytes(store: Project, tmp_path: Path) -> None:
    original, successor = _history(store)
    dumped = _export(store)
    lines = [json.loads(line) for line in dumped.splitlines()]
    content_lines = [line for line in lines if "content" in line]
    assert [line["content"] for line in content_lines] == sorted(
        {content_digest(DATA), content_digest(OTHER)}
    )
    target = _open_files(tmp_path / "imported")
    assert import_ops(open_backend(target.store_path), io.StringIO(dumped)) > 0
    imported = open_store(target.project_root, store=target.store_path)
    _assert_history(imported, original, successor)
    assert _export(imported) == dumped


def test_validation_reports_missing_content_referenced_only_by_an_operation(
    store: Project,
) -> None:
    original = _publish(store, "deleted")
    backend = open_backend(store.store_path)
    backend.delete_record(original["record_type"], original["id"])
    assert store.validate() == []
    with closing(sqlite3.connect(store.store_path / "canon.db", isolation_level=None)) as db:
        db.execute("DELETE FROM content WHERE digest=?", (content_digest(DATA),))
    assert any(
        original["id"] in error and f"missing content {content_digest(DATA)}" in error
        for error in store.validate()
    )


def test_validation_reports_missing_content_referenced_only_by_an_archive(store: Project) -> None:
    current = _publish(store, "archived", OTHER)
    digest = content_digest(DATA)
    backend = open_backend(store.store_path)
    with backend.transaction():
        backend.write_content(digest, DATA)
        backend.archive_history(with_revision({**current, "payload": {"digest": digest}}))
    assert store.validate() == []
    with closing(sqlite3.connect(store.store_path / "canon.db", isolation_level=None)) as db:
        db.execute("DELETE FROM content WHERE digest=?", (digest,))
    assert any(
        current["id"] in error and f"missing content {digest}" in error
        for error in store.validate()
    )


def test_import_rejects_legacy_owner_missing_a_required_content_field(
    store: Project, tmp_path: Path
) -> None:
    source = tmp_path / "legacy"
    backend = open_backend(source)
    legacy_schema: JsonObject = {
        "namespace": "files",
        "version": "1.0.0",
        "types": {
            "file": {"purpose": "File metadata", "lifecycle": "current", "fields": {}},
        },
    }
    backend.init(new_config({"files": "1.0.0"}), {"files": json.dumps(legacy_schema)})
    legacy = open_store(tmp_path, store=source)
    legacy.create(record_type="files:file", subject="incomplete", payload={})
    target = open_backend(store.store_path)
    before = store.change_token()
    with pytest.raises(StoreError, match="missing payload field 'digest'"):
        import_ops(target, io.StringIO(_export(legacy)))
    assert target.is_empty()
    assert store.change_token() == before


def test_shared_digest_is_exported_once(store: Project) -> None:
    _publish(store, "alpha", SHARED)
    _publish(store, "beta", SHARED)
    dumped = _export(store)
    content_lines = [json.loads(line) for line in dumped.splitlines() if '"content":' in line]
    assert content_lines == [
        {
            "content": content_digest(SHARED),
            "data": base64.b64encode(SHARED).decode("ascii"),
        }
    ]
    assert store.read_content(content_digest(SHARED)) == SHARED


def test_record_only_export_stays_compatible(tmp_path: Path) -> None:
    source = _open_notes(tmp_path / "notes")
    with closing(sqlite3.connect(source.store_path / "canon.db", isolation_level=None)) as db:
        db.execute("DROP TABLE IF EXISTS content")
    text_digest = content_digest(DATA)
    created = source.create(record_type="note", subject="plain", payload={"title": text_digest})
    dumped = _export(source)
    lines = [json.loads(line) for line in dumped.splitlines()]
    assert lines
    assert all("record_type" in line and "content" not in line for line in lines)
    assert _export(source) == dumped
    target = _open_notes(tmp_path / "imported-notes")
    assert import_ops(open_backend(target.store_path), io.StringIO(dumped)) == 1
    imported = open_store(target.project_root, store=target.store_path)
    assert imported.get(created["id"])["payload"] == {"title": text_digest}
    assert imported.validate() == []
    assert _content_count(imported) == 0


def test_backup_restore_keeps_historical_content(store: Project, tmp_path: Path) -> None:
    original, successor = _history(store)
    backup = open_backend(store.store_path).backup()
    restored = _restore_backup(store, backup, tmp_path / "restored")
    _assert_history(restored, original, successor)


def test_schema_sync_retains_historical_content(store: Project) -> None:
    original, successor = _history(store)
    backend = open_backend(store.store_path)
    unchanged = sync_store(backend, _installed(SCHEMA))
    assert unchanged["status"] == "synced"
    bumped: JsonObject = {
        "namespace": "files",
        "version": "1.0.1",
        "types": {
            "file": {
                "purpose": "One file and its metadata",
                "lifecycle": "current",
                "supersede_only": True,
                "fields": {
                    "digest": {"type": "content"},
                    "label": {"type": "string", "optional": True},
                },
            }
        },
    }
    updated = sync_store(backend, _installed(bumped))
    assert updated["status"] == "synced"
    synced = open_store(store.project_root, store=store.store_path)
    _assert_history(synced, original, successor)


def test_merge_copies_historical_and_shared_content(store: Project, tmp_path: Path) -> None:
    original, successor = _history(store)
    _publish(store, "shared", SHARED)
    target = _open_files(tmp_path / "target")
    kept = _publish(target, "kept", SHARED)
    summary = merge_store(open_backend(target.store_path), _schemas(target), store.store_path)
    assert summary["status"] == "valid"
    merged = open_store(target.project_root, store=target.store_path)
    _assert_history(merged, original, successor)
    assert merged.get(kept["id"]) == kept
    assert merged.read_content(content_digest(SHARED)) == SHARED
    assert _content_count(merged) == 3


def test_merge_keeps_content_referenced_only_by_an_operation(
    store: Project, tmp_path: Path
) -> None:
    original = _publish(store, "deleted")
    source = open_backend(store.store_path)
    source.delete_record(original["record_type"], original["id"])
    target = _open_files(tmp_path / "deleted-chain")
    backend = open_backend(target.store_path)
    merge_store(backend, _schemas(target), store.store_path)
    assert target.records() == []
    assert backend.read_chain(original["id"]) == source.read_chain(original["id"])
    assert target.read_content(content_digest(DATA)) == DATA
    token = target.change_token()
    with pytest.raises(MergeError, match="record ids already exist"):
        merge_store(backend, _schemas(target), store.store_path)
    assert target.change_token() == token


def test_cli_export_import_and_backup_roundtrip(
    store: Project, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    original, successor = _history(store)
    exported = tmp_path / "ops.jsonl"
    source_args = ["--root", str(store.project_root), "--store", str(store.store_path)]
    assert main([*source_args, "export", "--out", str(exported)]) == 0
    capsys.readouterr()
    target = _open_files(tmp_path / "cli-imported")
    target_args = ["--root", str(target.project_root), "--store", str(target.store_path)]
    assert main([*target_args, "import", str(exported)]) == 0
    capsys.readouterr()
    imported = open_store(target.project_root, store=target.store_path)
    _assert_history(imported, original, successor)
    assert main([*source_args, "backup"]) == 0
    backup = json.loads(capsys.readouterr().out)["backup"]
    assert isinstance(backup, str)
    restored = _restore_backup(store, backup, tmp_path / "cli-backup")
    _assert_history(restored, original, successor)


def _drop_last(lines: list[str]) -> list[str]:
    return lines[:-1]


def _corrupt_last(lines: list[str]) -> list[str]:
    digest = json.loads(lines[-1])["content"]
    replacement = json.dumps(
        {"content": digest, "data": base64.b64encode(b"corrupt").decode("ascii")},
        sort_keys=True,
        separators=(",", ":"),
    )
    return [*lines[:-1], replacement]


def _bad_encoding(lines: list[str]) -> list[str]:
    digest = json.loads(lines[-1])["content"]
    replacement = json.dumps(
        {"content": digest, "data": "%%%"},
        sort_keys=True,
        separators=(",", ":"),
    )
    return [*lines[:-1], replacement]


def _duplicate_last(lines: list[str]) -> list[str]:
    return [*lines, lines[-1]]


def _truncated(lines: list[str]) -> list[str]:
    return [*lines, "{"]


@pytest.mark.parametrize(
    ("mutate", "match"),
    [
        (_drop_last, "missing content"),
        (_corrupt_last, "content digest mismatch"),
        (_bad_encoding, "invalid content encoding"),
        (_duplicate_last, "duplicate content"),
        (_truncated, "import line"),
    ],
)
def test_malformed_import_rolls_back(
    store: Project,
    tmp_path: Path,
    mutate: Callable[[list[str]], list[str]],
    match: str,
) -> None:
    _history(store)
    lines = mutate(_export(store).splitlines())
    target = _open_files(tmp_path / "rejected")
    token = target.change_token()
    with pytest.raises(StoreError, match=match):
        import_ops(open_backend(target.store_path), io.StringIO("\n".join(lines) + "\n"))
    rejected = open_store(target.project_root, store=target.store_path)
    assert rejected.records() == []
    assert rejected.change_token() == token
    assert _content_count(rejected) == 0
    with pytest.raises(StoreError, match="missing content"):
        rejected.read_content(content_digest(DATA))


def test_corrupt_merge_leaves_target_unchanged(store: Project, tmp_path: Path) -> None:
    _history(store)
    target = _open_files(tmp_path / "merge-target")
    kept = _publish(target, "kept", SHARED)
    token = target.change_token()
    with closing(sqlite3.connect(store.store_path / "canon.db", isolation_level=None)) as db:
        db.execute("UPDATE content SET data=? WHERE digest=?", (b"corrupt", content_digest(DATA)))
    with pytest.raises((MergeError, StoreError), match="content digest mismatch"):
        merge_store(open_backend(target.store_path), _schemas(target), store.store_path)
    remaining = open_store(target.project_root, store=target.store_path)
    assert remaining.get(kept["id"]) == kept
    assert remaining.find("file", "sample") is None
    assert remaining.change_token() == token
    assert remaining.read_content(content_digest(SHARED)) == SHARED
    assert remaining.validate() == []


def test_incomplete_merge_leaves_target_unchanged(store: Project, tmp_path: Path) -> None:
    original, _successor = _history(store)
    target = _open_files(tmp_path / "merge-missing")
    kept = _publish(target, "kept", OTHER)
    token = target.change_token()
    with closing(sqlite3.connect(store.store_path / "canon.db", isolation_level=None)) as db:
        db.execute("DELETE FROM content WHERE digest=?", (content_digest(OTHER),))
    with pytest.raises((MergeError, StoreError), match="missing content"):
        merge_store(open_backend(target.store_path), _schemas(target), store.store_path)
    remaining = open_store(target.project_root, store=target.store_path)
    assert remaining.get(kept["id"]) == kept
    assert remaining.find("file", original["subject"]) is None
    assert remaining.change_token() == token
    assert remaining.read_content(content_digest(OTHER)) == OTHER


def test_incomplete_export_fails_before_writing_envelopes(store: Project) -> None:
    _history(store)
    with closing(sqlite3.connect(store.store_path / "canon.db", isolation_level=None)) as db:
        db.execute("DELETE FROM content WHERE digest=?", (content_digest(DATA),))
    output = io.StringIO()
    with pytest.raises(StoreError, match="missing content"):
        export_ops(open_backend(store.store_path), output)
    assert output.getvalue() == ""


def test_cli_export_preserves_an_existing_transfer_when_content_is_missing(
    store: Project, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _history(store)
    exported = tmp_path / "ops.jsonl"
    source_args = ["--root", str(store.project_root), "--store", str(store.store_path)]
    assert main([*source_args, "export", "--out", str(exported)]) == 0
    original = exported.read_bytes()
    assert original
    capsys.readouterr()
    with closing(sqlite3.connect(store.store_path / "canon.db", isolation_level=None)) as db:
        db.execute("DELETE FROM content WHERE digest=?", (content_digest(DATA),))
    assert main([*source_args, "export", "--out", str(exported)]) != 0
    assert "missing content" in capsys.readouterr().out
    assert exported.read_bytes() == original


def test_schema_sync_refuses_missing_content_without_changing_schema(
    store: Project,
) -> None:
    _history(store)
    backend = open_backend(store.store_path)
    snapshot = backend.read_snapshot("files")
    config = backend.load_config()
    with closing(sqlite3.connect(store.store_path / "canon.db", isolation_level=None)) as db:
        db.execute("DELETE FROM content WHERE digest=?", (content_digest(DATA),))
    bumped: JsonObject = {
        **SCHEMA,
        "version": "1.0.1",
        "types": {
            "file": {
                "purpose": "One file and its metadata",
                "lifecycle": "current",
                "supersede_only": True,
                "fields": {
                    "digest": {"type": "content"},
                    "label": {"type": "string", "optional": True},
                },
            }
        },
    }
    result = sync_store(backend, _installed(bumped))
    errors = result["errors"]
    assert result["status"] == "invalid"
    assert isinstance(errors, list)
    assert any("missing content" in str(error) for error in errors)
    remaining = open_backend(store.store_path)
    assert remaining.read_snapshot("files") == snapshot
    assert remaining.load_config() == config


def test_schema_sync_refuses_corrupt_content_without_changing_schema(
    store: Project,
) -> None:
    _history(store)
    backend = open_backend(store.store_path)
    snapshot = backend.read_snapshot("files")
    config = backend.load_config()
    with closing(sqlite3.connect(store.store_path / "canon.db", isolation_level=None)) as db:
        db.execute("UPDATE content SET data=? WHERE digest=?", (b"corrupt", content_digest(DATA)))
    bumped: JsonObject = {
        **SCHEMA,
        "version": "1.0.1",
        "types": {
            "file": {
                "purpose": "One file and its metadata",
                "lifecycle": "current",
                "supersede_only": True,
                "fields": {
                    "digest": {"type": "content"},
                    "label": {"type": "string", "optional": True},
                },
            }
        },
    }
    result = sync_store(backend, _installed(bumped))
    errors = result["errors"]
    assert result["status"] == "invalid"
    assert isinstance(errors, list)
    assert any("content digest mismatch" in str(error) for error in errors)
    remaining = open_backend(store.store_path)
    assert remaining.read_snapshot("files") == snapshot
    assert remaining.load_config() == config


def test_merge_validation_failure_rolls_back(store: Project, tmp_path: Path) -> None:
    _history(store)
    target_path = tmp_path / "stricter" / ".canon"
    target = open_backend(target_path)
    stricter: JsonObject = {
        **SCHEMA,
        "types": {
            "file": {
                "purpose": "A labelled file",
                "lifecycle": "current",
                "supersede_only": True,
                "fields": {"digest": {"type": "content"}, "label": {"type": "string"}},
            }
        },
    }
    target.init(new_config({"files": "1.0.0"}), {"files": json.dumps(stricter)})
    schemas = SchemaSet.load(target, target.load_config())
    token = target.change_token()
    with pytest.raises(MergeError, match="failed validation") as rejected:
        merge_store(target, schemas, store.store_path)
    assert "label" in str(rejected.value.details["errors"])
    assert list(target.iter_records()) == []
    assert list(target.iter_chains()) == []
    assert list(target.read_history()) == []
    assert list(target.iter_content()) == []
    assert target.change_token() == token
