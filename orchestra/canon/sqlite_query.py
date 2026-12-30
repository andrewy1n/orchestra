"""Query compilation and row selection for the SQLite canon store."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator

from orchestra.canon.errors import StoreError
from orchestra.canon.query import SCALAR_REFERENCE_FIELDS, RecordQuery, payload_value_matches
from orchestra.canon.sqlite_schema import (
    PAYLOAD_REFERENCE_FIELDS,
    RELATIONSHIPS_FIELD,
    TEXT_REFERENCE_FIELDS,
    TREE_REFERENCE_FIELDS,
    DbConnection,
    FunctionConnection,
    reference_is_indexed,
)
from orchestra.canon.types import JsonValue, Record


def derivation_rows(
    connection: DbConnection,
    eligible_types: tuple[str, ...],
    *,
    checked_record: Callable[[str], Record],
) -> Iterator[tuple[str, Record]]:
    marks = ", ".join("?" for _ in eligible_types)
    rows = connection.execute(
        "SELECT record_id, record_json FROM records "
        f"WHERE record_type IN ({marks}) "
        "UNION ALL SELECT record_id, record_json FROM records "
        f"WHERE relationships_json != '{{}}' AND record_type NOT IN ({marks})",
        eligible_types + eligible_types,
    ).fetchall()
    return _derivation_records(rows, checked_record)


def _derivation_records(
    rows: list[tuple[str, str]], checked_record: Callable[[str], Record]
) -> Iterator[tuple[str, Record]]:
    for record_id, raw in rows:
        try:
            yield record_id, checked_record(raw)
        except ValueError as exc:
            raise StoreError(str(exc)) from exc


def select_rows(
    connection: DbConnection,
    query: RecordQuery,
    *,
    refs_version: str | None,
    checked_record: Callable[[str], Record],
    errors: list[str] | dict[str, list[str]] | None = None,
) -> Iterator[tuple[str, Record, int]]:
    """Fetch the matching rows now and return an iterator that decodes them on demand."""
    predicates: list[str] = []
    params: list[str | int] = []
    type_predicate = -1
    if query.record_types is not None:
        marks = ", ".join("?" for _ in query.record_types)
        type_predicate = len(predicates)
        predicates.append(f"records.record_type IN ({marks})")
        params.extend(query.record_types)
    if query.lifecycle_state is not None:
        predicates.append("records.lifecycle_state = ?")
        params.append(query.lifecycle_state)
    if query.changed_after is not None:
        if not 0 <= query.changed_after <= 2**63 - 1:
            raise ValueError("changed_after must be a SQLite counter value")
        predicates.append("record_id IN (SELECT record_id FROM record_changes WHERE counter > ?)")
        params.append(query.changed_after)
    if query.record_ids is not None:
        predicates.append("record_id IN (SELECT value FROM json_each(?))")
        params.append(json.dumps(query.record_ids))
    if query.subject is not None:
        predicates.append("records.subject = ?")
        params.append(query.subject)
    if query.payload_reference is not None:
        field, values, depth = query.payload_reference
        if (
            (field in SCALAR_REFERENCE_FIELDS and depth == 0)
            or (field == "depends_on" and depth == 1)
            or (field in TREE_REFERENCE_FIELDS and depth == 1)
            or (field in TEXT_REFERENCE_FIELDS and depth == 0 and all(values))
        ) and reference_is_indexed(refs_version, field):
            predicates.append(
                "record_id IN (SELECT record_id FROM record_refs WHERE field = ? "
                "AND subject IN (SELECT value FROM json_each(?)))"
            )
            params.extend((field, json.dumps(values)))
        else:
            if depth:
                exists = (
                    "EXISTS (SELECT 1 FROM json_each(records.payload_json) AS field "
                    "JOIN json_tree(CASE WHEN field.type = 'array' THEN field.value END) "
                    "AS item WHERE field.key = ? AND item.type = 'text' "
                    "AND item.value IN (SELECT value FROM json_each(?)))"
                )
            else:
                exists = (
                    "EXISTS (SELECT 1 FROM json_each(records.payload_json) AS field "
                    "WHERE field.key = ? AND field.type = 'text' "
                    "AND field.value IN (SELECT value FROM json_each(?)))"
                )
            predicates.append(exists)
            params.extend((field, json.dumps(values)))
    if query.relationship_targets is not None:
        predicates.append(
            "record_id IN (SELECT record_id FROM record_refs WHERE field = ? "
            "AND subject IN (SELECT value FROM json_each(?)))"
        )
        params.extend((RELATIONSHIPS_FIELD, json.dumps(query.relationship_targets)))
    references = list(query.references)
    payload_equalities: list[tuple[str, JsonValue]] = []
    for field, value in query.payload_equalities:
        if field in SCALAR_REFERENCE_FIELDS and isinstance(value, str) and value:
            references.append((field, value))
        else:
            payload_equalities.append((field, value))
    for field, subject in references:
        if not reference_is_indexed(refs_version, field):
            path = f"$.{field}"
            function = "json_tree" if field in TREE_REFERENCE_FIELDS else "json_each"
            source = (
                f"{function}(CASE WHEN json_type(records.payload_json, ?) = 'array' "
                "THEN json_extract(records.payload_json, ?) END)"
                if field in TREE_REFERENCE_FIELDS
                else f"{function}(records.payload_json, ?)"
            )
            predicates.append(f"EXISTS (SELECT 1 FROM {source} WHERE type = 'text' AND value = ?)")
            params.extend(
                (path, path, subject) if field in TREE_REFERENCE_FIELDS else (path, subject)
            )
            continue
        predicates.append(
            "record_id IN (SELECT record_id FROM record_refs WHERE field = ? AND subject = ?)"
        )
        params.extend((field, subject))
    if query.references_subject is not None:
        marks = ", ".join("?" for _ in PAYLOAD_REFERENCE_FIELDS)
        predicates.append(
            "record_id IN (SELECT record_id FROM record_refs "
            f"WHERE subject = ? AND field IN ({marks}))"
        )
        params.extend((query.references_subject, *PAYLOAD_REFERENCE_FIELDS))
    if type_predicate >= 0 and any("record_refs" in predicate for predicate in predicates):
        predicates[type_predicate] = "+" + predicates[type_predicate]
    python_filter = bool(payload_equalities) and not isinstance(connection, FunctionConnection)
    if isinstance(connection, FunctionConnection) and payload_equalities:
        connection.create_function(
            "payload_value_matches", 3, payload_value_matches, deterministic=True
        )
        for field, value in payload_equalities:
            predicates.append("payload_value_matches(records.payload_json, ?, ?)")
            params.extend((field, json.dumps(value)))
    rows = connection.execute(
        "SELECT records.record_json, "
        "COALESCE((SELECT MIN(rowid) FROM ops WHERE ops.record_id = records.record_id), 0), "
        "records.record_id FROM records"
        + (" WHERE " + " AND ".join(predicates) if predicates else "")
        + " ORDER BY records.record_type, records.record_id",
        params,
    ).fetchall()
    return _decoded_rows(rows, checked_record, errors, payload_equalities if python_filter else [])


def _decoded_rows(
    rows: list[tuple[str, int, str]],
    checked_record: Callable[[str], Record],
    errors: list[str] | dict[str, list[str]] | None,
    python_filters: list[tuple[str, JsonValue]],
) -> Iterator[tuple[str, Record, int]]:
    for row in rows:
        try:
            record = checked_record(row[0])
        except (ValueError, StoreError) as exc:
            if errors is None:
                raise StoreError(str(exc)) from exc
            bucket = errors if isinstance(errors, list) else errors.setdefault(row[2], [])
            bucket.append(str(exc))
            continue
        if python_filters and not all(
            payload_value_matches(json.dumps(record.get("payload", {})), field, json.dumps(value))
            for field, value in python_filters
        ):
            continue
        yield row[2], record, row[1]
