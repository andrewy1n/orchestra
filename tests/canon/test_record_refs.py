"""record_refs triggers, the change counter, and migration of an older store."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from conftest import Cli, Site, make_git_repo

from orchestra.canon.backend import open_backend
from orchestra.canon.errors import StoreError, UnmigratedStoreError
from orchestra.canon.project import Project, open_store
from orchestra.canon.query import RecordQuery
from orchestra.canon.sqlite_backend import SqliteBackend
from orchestra.canon.types import JsonObject
from orchestra.canon.workspace import Access, Workspace

REFS_MODULE: dict[str, object] = {
    "namespace": "refs",
    "version": "0.1.0",
    "types": {
        "item": {
            "purpose": "A staged record with reference fields",
            "lifecycle": "staged",
            "fields": {
                "title": {"type": "string"},
                "effort": {"type": "string", "optional": True},
                "milestone": {"type": "string", "optional": True},
                "phase": {"type": "string", "optional": True},
                "work_item": {"type": "string", "optional": True},
                "assignment": {"type": "string", "optional": True},
                "acceptance": {"type": "string", "optional": True},
                "idea": {"type": "string", "optional": True},
                "artifact_pins": {"list": {"type": "string"}, "optional": True},
            },
        },
        "note": {
            "purpose": "An event that can be corrected",
            "lifecycle": "event",
            "fields": {
                "message": {"type": "string"},
                "phase": {"type": "string", "optional": True},
            },
        },
    },
}

_REF_FIELDS = ("effort", "milestone", "phase", "work_item", "assignment", "acceptance")
_GATE = "record_refs_schema"
_EPOCH = "change_epoch"
_COUNTER = "change_counter"


def expected_refs(payload: object) -> set[tuple[str, str]]:
    if not isinstance(payload, dict):
        return set()
    rows: set[tuple[str, str]] = set()
    for field in _REF_FIELDS:
        value = payload.get(field)
        if isinstance(value, str) and value != "":
            rows.add((field, value))
    depends_on = payload.get("depends_on")
    if isinstance(depends_on, list):
        for entry in depends_on:
            if isinstance(entry, str) and entry != "":
                rows.add(("depends_on", entry))
    return rows


def _db(project: Project) -> Path:
    return project.store_path / "canon.db"


def _connect(project: Project) -> sqlite3.Connection:
    return sqlite3.connect(_db(project))


def stored_refs(project: Project, record_id: str | None = None) -> set[tuple[str, str]]:
    with _connect(project) as connection:
        if record_id is None:
            rows = connection.execute(
                "SELECT field, subject FROM record_refs WHERE field != 'relationships'"
            )
        else:
            rows = connection.execute(
                "SELECT field, subject FROM record_refs WHERE record_id=? "
                "AND field != 'relationships'",
                (record_id,),
            )
        return {(str(field), str(subject)) for field, subject in rows}


def stored_triples(project: Project) -> set[tuple[str, str, str]]:
    with _connect(project) as connection:
        rows = connection.execute(
            "SELECT record_id, field, subject FROM record_refs WHERE field != 'relationships'"
        )
        return {(str(record_id), str(field), str(subject)) for record_id, field, subject in rows}


def payload_triples(project: Project) -> set[tuple[str, str, str]]:
    found: set[tuple[str, str, str]] = set()
    for record in project.records():
        for field, subject in expected_refs(record.get("payload")):
            found.add((record["id"], field, subject))
    return found


def token_parts(token: str) -> tuple[str, int]:
    assert len(token) == 64
    assert all(char in "0123456789abcdef" for char in token)
    return token[:32], int(token[32:], 16)


def meta_value(project: Project, key: str) -> str | None:
    with _connect(project) as connection:
        row = connection.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return None if row is None else str(row[0])


def strip_record_refs(project: Project) -> None:
    with _connect(project) as connection:
        for name in ("records_refs_insert", "records_refs_update", "records_refs_delete"):
            connection.execute(f"DROP TRIGGER IF EXISTS {name}")
        connection.execute("DROP TABLE IF EXISTS record_refs")
        connection.execute(
            "DELETE FROM meta WHERE key IN (?, ?, ?)",
            (_GATE, _EPOCH, _COUNTER),
        )


def _changed(before: str, after: str) -> None:
    assert after != before
    epoch_before, counter_before = token_parts(before)
    epoch_after, counter_after = token_parts(after)
    assert epoch_after == epoch_before
    assert counter_after > counter_before


@pytest.fixture
def refs_project(cli: Cli, site: Site, repo: Path) -> Project:
    site.publish(json.loads(json.dumps(REFS_MODULE)))
    cli.ok("init", "--schemas", "refs")
    return open_store(repo)


def test_writes_keep_record_refs_equal_to_the_payloads(refs_project: Project) -> None:
    assert meta_value(refs_project, "format") == "canon-sqlite/1"
    initial = refs_project.change_token()
    epoch, counter = token_parts(initial)
    assert counter == 0

    base_payload: JsonObject = {"title": "Base", "phase": "store-query", "effort": ""}
    base = refs_project.create(record_type="refs:item", subject="base", payload=base_payload)
    assert expected_refs(base_payload) == {("phase", "store-query")}
    assert stored_refs(refs_project, base["id"]) == {("phase", "store-query")}
    _changed(initial, refs_project.change_token())

    backend = open_backend(refs_project.store_path)
    unchanged = backend.change_token()
    with pytest.raises(StoreError, match="already exists"):
        backend.create_record(base)
    assert backend.change_token() == unchanged

    child_payload = {
        "title": "Child",
        "effort": "read-performance",
        "milestone": "m1",
        "phase": "store-query",
        "work_item": "sq-store-refs-counter",
        "assignment": "subagent",
        "acceptance": "R2",
        "depends_on": ["base"],
    }
    child = refs_project.create(record_type="refs:item", subject="child", payload=child_payload)
    child_refs = {
        ("effort", "read-performance"),
        ("milestone", "m1"),
        ("phase", "store-query"),
        ("work_item", "sq-store-refs-counter"),
        ("assignment", "subagent"),
        ("acceptance", "R2"),
        ("depends_on", "base"),
    }
    assert expected_refs(child_payload) == child_refs
    assert stored_refs(refs_project, child["id"]) == child_refs
    _changed(unchanged, refs_project.change_token())

    before_update = refs_project.change_token()
    updated = refs_project.update(child["id"], payload={"phase": "next", "milestone": ""})
    assert stored_refs(refs_project, updated["id"]) == {
        ("effort", "read-performance"),
        ("phase", "next"),
        ("work_item", "sq-store-refs-counter"),
        ("assignment", "subagent"),
        ("acceptance", "R2"),
        ("depends_on", "base"),
    }
    _changed(before_update, refs_project.change_token())

    before_supersede = refs_project.change_token()
    superseded = refs_project.supersede(base["id"], payload={"title": "Base 2", "phase": "later"})
    assert stored_refs(refs_project, superseded["predecessor"]["id"]) == {("phase", "store-query")}
    assert stored_refs(refs_project, superseded["record"]["id"]) == {("phase", "later")}
    _changed(before_supersede, refs_project.change_token())

    before_note = refs_project.change_token()
    note = refs_project.create(
        record_type="refs:note",
        subject="n",
        payload={"message": "noted", "phase": "store-query"},
    )
    _changed(before_note, refs_project.change_token())
    before_correct = refs_project.change_token()
    corrected = refs_project.correct(note["id"], payload={"phase": "fixed"})
    assert stored_refs(refs_project, note["id"]) == {("phase", "store-query")}
    assert stored_refs(refs_project, corrected["record"]["id"]) == {("phase", "fixed")}
    _changed(before_correct, refs_project.change_token())

    before_delete = refs_project.change_token()
    open_backend(refs_project.store_path).delete_record(updated["record_type"], updated["id"])
    assert stored_refs(refs_project, updated["id"]) == set()
    _changed(before_delete, refs_project.change_token())
    assert token_parts(refs_project.change_token())[0] == epoch
    assert stored_triples(refs_project) == payload_triples(refs_project)
    assert refs_project.validate() == []


def test_raw_sql_writes_keep_record_refs(refs_project: Project) -> None:
    refs_project.create(
        record_type="refs:item",
        subject="base",
        payload={"title": "Base", "phase": "store-query"},
    )
    inserted = {
        "effort": "read-performance",
        "milestone": "",
        "phase": "store-query",
        "work_item": "sq-store-refs-counter",
        "assignment": "subagent",
        "acceptance": "R2",
        "depends_on": ["base", "", "base", 1, None],
    }
    inserted_refs = {
        ("effort", "read-performance"),
        ("phase", "store-query"),
        ("work_item", "sq-store-refs-counter"),
        ("assignment", "subagent"),
        ("acceptance", "R2"),
        ("depends_on", "base"),
    }
    assert expected_refs(inserted) == inserted_refs
    record_id = "rec-old-writer"
    before_insert = refs_project.change_token()
    with _connect(refs_project) as connection:
        connection.execute(
            "INSERT INTO records VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                record_id,
                "refs:item",
                "old-writer",
                "planned",
                "sha256:old",
                "2026-01-01T00:00:00+00:00",
                json.dumps(inserted),
                "",
                "{}",
                "{}",
            ),
        )
    assert stored_refs(refs_project, record_id) == inserted_refs
    _changed(before_insert, refs_project.change_token())

    revised = {
        "effort": "",
        "phase": "next",
        "depends_on": ["base"],
    }
    before_update = refs_project.change_token()
    with _connect(refs_project) as connection:
        connection.execute(
            "UPDATE records SET payload_json=? WHERE record_id=?",
            (json.dumps(revised), record_id),
        )
    assert stored_refs(refs_project, record_id) == {("phase", "next"), ("depends_on", "base")}
    assert expected_refs(revised) == {("phase", "next"), ("depends_on", "base")}
    _changed(before_update, refs_project.change_token())

    with _connect(refs_project) as connection:
        connection.execute(
            "UPDATE OR ABORT records SET payload_json=? WHERE record_id=?",
            (json.dumps(inserted), record_id),
        )
    assert stored_refs(refs_project, record_id) == inserted_refs

    with _connect(refs_project) as connection:
        connection.execute(
            "UPDATE records SET payload_json=? WHERE record_id=?",
            (json.dumps({"phase": "next", "depends_on": "not an array"}), record_id),
        )
    assert stored_refs(refs_project, record_id) == {("phase", "next")}


def test_import_and_merge_rotate_the_epoch_and_keep_refs(
    refs_project: Project, cli: Cli, repo: Path, tmp_path: Path
) -> None:
    refs_project.create(
        record_type="refs:item",
        subject="base",
        payload={"title": "Base", "phase": "store-query", "effort": "read-performance"},
    )
    refs_project.create(
        record_type="refs:item",
        subject="child",
        payload={"title": "Child", "depends_on": ["base"], "phase": "store-query"},
    )
    exported = tmp_path / "ops.jsonl"
    assert cli("export", "--out", str(exported)).code == 0

    imported_root = make_git_repo(tmp_path / "imported")
    assert cli("init", "--schemas", "refs", root=imported_root).code == 0
    imported = open_store(imported_root)
    before_import = imported.change_token()
    assert cli("import", str(exported), root=imported_root).code == 0
    after_import = open_store(imported_root).change_token()
    assert token_parts(after_import)[0] != token_parts(before_import)[0]
    imported = open_store(imported_root)
    assert stored_triples(imported) == payload_triples(imported)
    assert imported.validate() == []

    merged_root = make_git_repo(tmp_path / "merged")
    assert cli("init", "--schemas", "refs", root=merged_root).code == 0
    merged = open_store(merged_root)
    merged.create(
        record_type="refs:item",
        subject="kept",
        payload={"title": "Kept", "acceptance": "R3"},
    )
    before_merge = merged.change_token()
    merged_result = cli("merge", str(repo / ".canon"), "--format", "json", root=merged_root)
    assert merged_result.code == 0, merged_result.out + merged_result.err
    merged = open_store(merged_root)
    assert token_parts(merged.change_token())[0] != token_parts(before_merge)[0]
    assert stored_triples(merged) == payload_triples(merged)
    assert merged.validate() == []
    assert {record["subject"] for record in merged.list("refs:item")} == {"kept", "base", "child"}


def test_change_token_reads_one_meta_row(
    refs_project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    backend = open_backend(refs_project.store_path)
    assert isinstance(backend, SqliteBackend)
    reader = SqliteBackend(refs_project.store_path, refs_project.store_path, read_only=True)
    seen: list[str] = []
    real_connect = sqlite3.connect

    def connect(
        database: str | Path, *, timeout: float, isolation_level: None, uri: bool = False
    ) -> sqlite3.Connection:
        connection = real_connect(
            database, timeout=timeout, isolation_level=isolation_level, uri=uri
        )
        connection.set_trace_callback(seen.append)
        return connection

    monkeypatch.setattr(sqlite3, "connect", connect)
    for current in (backend, reader):
        seen.clear()
        current.change_token()
        meta_reads = [statement for statement in seen if "meta" in statement.casefold()]
        record_reads = [
            statement
            for statement in seen
            if "records" in statement.casefold() and "record_refs" not in statement.casefold()
        ]
        assert len(meta_reads) == 1
        assert "change_epoch" in meta_reads[0]
        assert "change_counter" in meta_reads[0]
        assert record_reads == []


def test_unmigrated_store_errors_when_read_only_and_migrates_when_writable(
    refs_project: Project, cli: Cli, repo: Path
) -> None:
    refs_project.create(
        record_type="refs:item",
        subject="base",
        payload={
            "title": "Base",
            "phase": "store-query",
            "effort": "read-performance",
            "depends_on": [],
        },
    )
    child = refs_project.create(
        record_type="refs:item",
        subject="child",
        payload={"title": "Child", "work_item": "sq-store-refs-counter", "depends_on": ["base"]},
    )
    expected = payload_triples(refs_project)
    strip_record_refs(refs_project)

    with pytest.raises(UnmigratedStoreError, match="canon validate"):
        SqliteBackend(refs_project.store_path, refs_project.store_path, read_only=True)
    with pytest.raises(UnmigratedStoreError, match="canon validate"):
        open_store(repo, read_only=True)
    with pytest.raises(UnmigratedStoreError, match="canon validate"):
        Workspace.resolve(repo, access=Access.READ)
    with pytest.raises(UnmigratedStoreError, match="canon validate"):
        Workspace.resolve(repo, store=repo, access=Access.READ)
    read_only = cli("--read-only", "validate")
    assert read_only.code != 0
    assert "canon validate" in read_only.out + read_only.err

    migrated = Workspace.resolve(repo, access=Access.WRITE).open()
    assert stored_triples(migrated) == expected
    assert migrated.validate() == []
    assert meta_value(migrated, "format") == "canon-sqlite/1"
    with _connect(migrated) as connection:
        indexes = {str(row[1]) for row in connection.execute("PRAGMA index_list(record_refs)")}
        triggers = {
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name='records'"
            )
        }
        field_subject = connection.execute(
            "PRAGMA index_info(record_refs_field_subject)"
        ).fetchall()
        by_record = connection.execute("PRAGMA index_info(record_refs_record_id)").fetchall()
    assert {"record_refs_field_subject", "record_refs_record_id"} <= indexes
    assert [row[2] for row in field_subject] == ["field", "subject"]
    assert [row[2] for row in by_record] == ["record_id"]
    assert {"records_refs_insert", "records_refs_update", "records_refs_delete"} <= triggers

    updated = migrated.update(child["id"], payload={"phase": "migrated"})
    assert ("phase", "migrated") in stored_refs(migrated, updated["id"])
    assert stored_triples(migrated) == payload_triples(migrated)

    strip_record_refs(migrated)
    pinned = Workspace.resolve(repo, store=repo, access=Access.WRITE).open()
    assert stored_triples(pinned) == payload_triples(pinned)
    strip_record_refs(pinned)
    validated = cli("validate", "--format", "json")
    assert validated.code == 0, validated.out + validated.err
    assert stored_triples(open_store(repo)) == payload_triples(open_store(repo))


def test_validate_reports_a_tampered_record_ref(refs_project: Project, cli: Cli) -> None:
    record = refs_project.create(
        record_type="refs:item",
        subject="base",
        payload={"title": "Base", "phase": "store-query"},
    )
    with _connect(refs_project) as connection:
        connection.execute(
            "INSERT INTO record_refs(record_id, field, subject) VALUES (?, 'phase', 'tampered')",
            (record["id"],),
        )
        connection.execute(
            "INSERT INTO record_refs(record_id, field, subject) VALUES ('orphan', 'phase', 'gone')"
        )
    errors = refs_project.validate()
    assert any(
        "record_refs differ from payload" in error and "tampered" in error for error in errors
    )
    result = cli("validate", "--format", "text")
    assert result.code != 0
    assert "record_refs" in result.out
    assert "tampered" in result.out
    assert "orphan: record_refs differ from payload" in result.out


def test_select_dependencies_and_changes(refs_project: Project, cli: Cli) -> None:
    assert refs_project.records_changed_since("invalid token") is None
    with pytest.raises(ValueError, match="SQLite counter"):
        refs_project.select_records(RecordQuery(changed_after=-1))

    base = refs_project.create(record_type="refs:item", subject="base", payload={"title": "Base"})
    child = refs_project.create(
        record_type="refs:item",
        subject="child",
        payload={"title": "Child", "phase": "base", "depends_on": ["base"]},
    )
    before = refs_project.records()
    _, counter = token_parts(refs_project.change_token())
    assert refs_project.select_records(RecordQuery(references=(("depends_on", "base"),))) == [
        r for r in before if r["id"] == child["id"]
    ]
    assert refs_project.select_records(RecordQuery(references_subject="base")) == [
        r for r in before if r["id"] == child["id"]
    ]

    listed = cli.ok("list", "--where", 'payload.depends_on=["base"]')
    assert listed is not None
    assert [r["id"] for r in listed["records"]] == [child["id"]]
    scalar = cli.ok("list", "--where", "payload.depends_on=base")
    assert scalar is not None and scalar["count"] == 0
    mixed = cli.ok("list", "--where", "payload.phase=base", "--where", "subject=child")
    assert mixed is not None
    assert [r["id"] for r in mixed["records"]] == [child["id"]]
    excluded = cli.ok("list", "--where", "payload.phase=base", "--where", "subject=base")
    assert excluded is not None and excluded["count"] == 0

    refs_project.update(base["id"], payload={"title": "Updated"})
    refs_project.update(base["id"], payload={"title": "Updated again"})
    after = refs_project.records()
    assert refs_project.select_records(RecordQuery(changed_after=counter)) == [
        r for r in after if r["id"] == base["id"]
    ]
    assert refs_project.select_records(
        RecordQuery(record_types=("refs:item",), lifecycle_state=child["lifecycle_state"])
    ) == [r for r in after if r["lifecycle_state"] == child["lifecycle_state"]]

    with _connect(refs_project) as connection:
        connection.execute(
            "UPDATE records SET record_json=json_set(record_json, '$.body', 'tampered') "
            "WHERE record_id=?",
            (base["id"],),
        )
    with pytest.raises(StoreError, match="revision tamper"):
        refs_project.select_records(RecordQuery(changed_after=counter))


def test_query_upgrade_starts_new_counter_epoch(refs_project: Project) -> None:
    original = refs_project.create(
        record_type="refs:item", subject="original", payload={"title": "Original"}
    )
    old_epoch, _ = token_parts(refs_project.change_token())
    with _connect(refs_project) as connection:
        connection.execute("UPDATE meta SET value='1' WHERE key=?", (_GATE,))

    with pytest.raises(UnmigratedStoreError):
        open_store(refs_project.project_root, read_only=True)
    upgraded = open_store(refs_project.project_root)
    epoch, counter = token_parts(upgraded.change_token())
    assert epoch != old_epoch
    assert counter == 0
    assert upgraded.select_records(RecordQuery(changed_after=counter)) == []
    upgraded.update(original["id"], payload={"title": "Updated"})
    assert upgraded.select_records(RecordQuery(changed_after=counter)) == upgraded.records()


def test_artifact_references_are_backfilled_and_indexed_on_write(refs_project: Project) -> None:
    payload: JsonObject = {
        "title": "Artifact references",
        "idea": "proposal",
        "artifact_pins": ["revision"],
    }
    existing = refs_project.create(record_type="refs:item", subject="existing", payload=payload)
    with _connect(refs_project) as connection:
        connection.execute("DELETE FROM record_refs WHERE record_id=?", (existing["id"],))
        connection.execute("UPDATE meta SET value='4' WHERE key=?", (_GATE,))

    reader = open_store(refs_project.project_root, read_only=True)
    assert reader.validate() == []
    by_idea = reader.select_records(RecordQuery(references=(("idea", "proposal"),)))
    by_pin = reader.select_records(
        RecordQuery(payload_reference=("artifact_pins", ("revision",), 1))
    )
    assert [record["id"] for record in by_idea] == [existing["id"]]
    assert [record["id"] for record in by_pin] == [existing["id"]]
    assert meta_value(refs_project, _GATE) == "4"

    upgraded = open_store(refs_project.project_root)
    expected = {("idea", "proposal"), ("artifact_pins", "revision")}
    assert stored_refs(upgraded, existing["id"]) == expected
    created = upgraded.create(record_type="refs:item", subject="new", payload=payload)
    assert stored_refs(upgraded, created["id"]) == expected
    assert upgraded.validate() == []


def test_changes_report_deleted_records_alongside_insertions(refs_project: Project) -> None:
    original = refs_project.create(
        record_type="refs:item", subject="original", payload={"title": "Original"}
    )
    token = refs_project.change_token()
    backend = open_backend(refs_project.store_path)
    backend.delete_record("refs:item", original["id"])
    replacement = refs_project.create(
        record_type="refs:item", subject="replacement", payload={"title": "Replacement"}
    )

    changes = refs_project.records_changed_since(token)
    assert changes is not None
    assert changes.token == refs_project.change_token()
    assert changes.deleted == (original["id"],)
    assert [record["id"] for record in changes.records] == [replacement["id"]]


def test_reference_migration_rolls_back_on_invalid_payload_json(refs_project: Project) -> None:
    record = refs_project.create(
        record_type="refs:item", subject="broken", payload={"title": "Broken"}
    )
    strip_record_refs(refs_project)
    with _connect(refs_project) as connection:
        connection.execute(
            "UPDATE records SET payload_json='invalid json' WHERE record_id=?", (record["id"],)
        )
    with pytest.raises(StoreError, match="malformed JSON"):
        open_store(refs_project.project_root).records()
    assert meta_value(refs_project, _GATE) is None
    with _connect(refs_project) as connection:
        assert (
            connection.execute("SELECT name FROM sqlite_master WHERE name='record_refs'").fetchone()
            is None
        )


def test_every_schema_reference_field_is_in_the_record_refs_index() -> None:
    from orchestra.canon.incremental import _references
    from orchestra.canon.schema import SchemaSet, load_module
    from orchestra.canon.sqlite_backend import INDEXED_REFERENCE_FIELDS

    root = Path(__file__).resolve().parents[2] / ".canon" / "schemas"
    schemas = SchemaSet({path.stem: load_module(path) for path in sorted(root.glob("*.json"))})
    fields = {ref.field for refs in _references(schemas).values() for ref in refs}

    assert fields <= INDEXED_REFERENCE_FIELDS


def relationship_rows(project: Project, record_id: str) -> set[str]:
    with _connect(project) as connection:
        rows = connection.execute(
            "SELECT subject FROM record_refs WHERE record_id=? AND field='relationships'",
            (record_id,),
        )
        return {str(subject) for (subject,) in rows}


def test_relationship_targets_are_indexed_and_queried_without_a_scan(
    refs_project: Project,
) -> None:
    base = refs_project.create(record_type="refs:item", subject="base", payload={"title": "a"})
    superseded = refs_project.supersede(base["id"], payload={"title": "b"})
    successor = superseded["record"]["id"]

    assert relationship_rows(refs_project, successor) == {base["id"]}
    found = refs_project.select_records(RecordQuery(relationship_targets=(base["id"],)))
    assert [record["id"] for record in found] == [successor]
    assert refs_project.select_records(RecordQuery(relationship_targets=("rec-missing",))) == []


def test_raw_relationship_writes_keep_relationship_rows(refs_project: Project) -> None:
    base = refs_project.create(record_type="refs:item", subject="base", payload={"title": "a"})
    with _connect(refs_project) as connection:
        connection.execute("BEGIN")
        connection.execute(
            "UPDATE records SET relationships_json=? WHERE record_id=?",
            (
                json.dumps({"supersedes": ["rec-a", "rec-b"], "extra": {"x": ["rec-c", ""]}}),
                base["id"],
            ),
        )
        connection.commit()

    assert relationship_rows(refs_project, base["id"]) == {"rec-a", "rec-b", "rec-c"}
