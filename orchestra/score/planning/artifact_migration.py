"""Import historical path pins and the revised planning-system design."""

from __future__ import annotations

import hashlib
import itertools
import json
import re
import sqlite3
from collections.abc import Callable, Iterable, Sequence
from contextlib import closing
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from typing import TypeVar

from orchestra.canon.backend import open_backend
from orchestra.canon.content import content_digest
from orchestra.canon.errors import ReadOnlyStoreError, StoreError
from orchestra.canon.lifecycle import is_inactive, is_superseded
from orchestra.canon.payload_view import payload_field
from orchestra.canon.project import Project
from orchestra.canon.sync import sync_store
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.workspace import data_dir
from orchestra.score.planning.artifact_records import (
    ARTIFACT_TYPE,
    export,
    publication_format,
    publish,
)
from orchestra.score.planning.artifacts import MAPPING_TYPE, mapping_records
from orchestra.score.planning.blueprint import (
    BLUEPRINT_TYPE,
    Blueprint,
    compute_contract_sha256,
    read_blueprint,
)
from orchestra.tools.artifacts import ArtifactError, relative_path, resolve_pinned
from orchestra.tools.errors import OrchestraError
from orchestra.tools.git import Git

PLANNING_SYSTEM = "planning-system"
DECISIONS_SUBJECT = "planning-system-decisions"
_HEADING = re.compile(r"^(#{1,6})([ \t]+.*)$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_TRACKED_PREFIXES = (".orchestra/artifacts/", "docs/plans/")
_MAX_COMBINATIONS = 4096


class MigrationError(OrchestraError):
    pass


_T = TypeVar("_T")


@dataclass(frozen=True)
class _Failure:
    message: str


def _attempt(action: Callable[[], _T]) -> _T | _Failure:
    """Return the migration failure as a value so the inventory lists every problem."""
    try:
        return action()
    except (ArtifactError, MigrationError, StoreError) as exc:
        return _Failure(str(exc))


@dataclass(frozen=True)
class MappingPlan:
    contract_sha256: str
    path: str
    digest: str
    data: bytes
    existing_artifact: str | None = None
    existing_mapping: str | None = None


@dataclass
class MigrationReport:
    applied: bool
    mappings: list[MappingPlan] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    accepted_unrecoverable: list[str] = field(default_factory=list)
    conflicts: list[str] = field(default_factory=list)
    mismatches: list[str] = field(default_factory=list)
    missing_bytes: list[str] = field(default_factory=list)
    tracked_paths: list[str] = field(default_factory=list)
    retirement_candidates: list[str] = field(default_factory=list)
    planning_system_decisions: str | None = None
    backup: str | None = None
    decisions_bytes: bytes | None = None

    @property
    def ok(self) -> bool:
        return not (self.unresolved or self.conflicts or self.mismatches or self.missing_bytes)

    def as_json(self) -> JsonObject:
        return {
            "applied": self.applied,
            "ok": self.ok,
            "mappings": [
                {
                    "contract_sha256": item.contract_sha256,
                    "path": item.path,
                    "digest": item.digest,
                    "artifact": item.existing_artifact,
                    "mapping": item.existing_mapping,
                }
                for item in self.mappings
            ],
            "unresolved": list(self.unresolved),
            "accepted_unrecoverable": list(self.accepted_unrecoverable),
            "conflicts": list(self.conflicts),
            "mismatches": list(self.mismatches),
            "missing_bytes": list(self.missing_bytes),
            "tracked_paths": list(self.tracked_paths),
            "retirement_candidates": list(self.retirement_candidates),
            "planning_system_decisions": self.planning_system_decisions,
            "backup": self.backup,
        }


def mapping_subject(contract_sha256: str, path: str) -> str:
    digest = hashlib.sha256(f"{contract_sha256}\0{path}".encode()).hexdigest()
    return f"map-{digest}"


def artifact_subject(path: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", path).strip("-.")
    return f"legacy-{slug or 'artifact'}"


def _headings(lines: Sequence[str]) -> dict[int, re.Match[str]]:
    headings: dict[int, re.Match[str]] = {}
    fence = ""
    for index, line in enumerate(lines):
        marker = _FENCE.match(line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
        elif marker:
            fence = marker[1]
        elif match := _HEADING.match(line):
            headings[index] = match
    return headings


def restore_heading_levels(text: str) -> str:
    headings = _headings(text.splitlines())
    if not headings:
        return text
    shift = min(len(heading[1]) for heading in headings.values()) - 1
    lines = text.splitlines(keepends=True)
    for index in headings:
        lines[index] = lines[index][shift:]
    return "".join(lines)


def extract_locked_input(body: str) -> str:
    lines = body.splitlines()
    headings = _headings(lines)
    top_sections = [index for index, heading in headings.items() if len(heading[1]) <= 2]
    goal = next((index for index in top_sections if lines[index].strip() == "## Goal"), None)
    if goal is None:
        raise MigrationError("planning-system milestone has no Goal section")
    title = re.compile(r"^#{1,6}[ \t]+Planning System [—–-] Decisions(?:[ \t]|$)")
    end = next(
        (
            index
            for index in top_sections
            if index > goal and lines[index].strip() == "## Exit criteria"
        ),
        len(lines),
    )
    starts = [index for index in headings if goal < index < end and title.match(lines[index])]
    if len(starts) != 1:
        raise MigrationError("planning-system Goal must contain one Decisions title")
    start = starts[0]
    if any(goal < index < start for index in top_sections):
        raise MigrationError("Decisions title is outside the planning-system Goal section")
    level = len(headings[start][1])
    end = next(
        (
            index
            for index, heading in headings.items()
            if start < index < end and len(heading[1]) <= level
        ),
        end,
    )
    return restore_heading_levels("\n".join(lines[start:end]).rstrip() + "\n")


def _is_retained_backup(path: Path, token: str) -> bool:
    try:
        with closing(sqlite3.connect(f"{path.as_uri()}?mode=ro&immutable=1", uri=True)) as backup:
            records = backup.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='records'"
            ).fetchone()
            epoch = backup.execute("SELECT value FROM meta WHERE key = 'change_epoch'").fetchone()
            counter = backup.execute(
                "SELECT value FROM meta WHERE key = 'change_counter'"
            ).fetchone()
            if not (records and epoch and counter):
                return False
            if f"{epoch[0]}{int(counter[0]):032x}" != token:
                return False
            if backup.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise MigrationError(
                    f"backup {path} matches the store but fails its integrity check"
                )
            return True
    except (sqlite3.DatabaseError, ValueError) as exc:
        raise MigrationError(f"cannot read backup {path}: {exc}") from exc


def _retained_backup(project: Project) -> str | None:
    directory = data_dir(project) / "backups"
    token = project.change_token()
    for path in sorted(directory.glob("*.db"), reverse=True):
        if path.is_symlink() or not path.is_file():
            continue
        if _is_retained_backup(path, token):
            return str(path)
    return None


def _tracked_planning_files(root: Path) -> dict[str, str | None]:
    git = Git(root)
    if not git.is_repository():
        return {}
    entries = git.text("ls-files", "--stage", "-z").split("\0")
    tracked: dict[str, str | None] = {}
    for entry in filter(None, entries):
        metadata, path = entry.split("\t", 1)
        if path.startswith(_TRACKED_PREFIXES):
            mode, oid, stage = metadata.split()
            tracked[path] = oid if mode in {"100644", "100755"} and stage == "0" else None
    return tracked


def _retirement_candidates(
    root: Path, tracked: dict[str, str | None], mappings: Sequence[MappingPlan]
) -> list[str]:
    verified: dict[str, set[bytes]] = {}
    pending: set[str] = set()
    for item in mappings:
        if item.existing_mapping:
            verified.setdefault(item.path, set()).add(item.data)
        else:
            pending.add(item.path)
    indexed = {
        path: oid
        for path, oid in tracked.items()
        if oid and path in verified and path not in pending
    }
    if not indexed:
        return []
    contents = Git(root).read_blobs(tuple(dict.fromkeys(indexed.values())))
    candidates: list[str] = []
    for path, oid in sorted(indexed.items()):
        if contents[oid] not in verified[path]:
            continue
        file = root / path
        if file.is_symlink() or (file.exists() and not file.is_file()):
            continue
        if file.is_file() and resolve_pinned(root, path)[1].read_bytes() not in verified[path]:
            continue
        candidates.append(path)
    return candidates


def _unique_blobs(blobs: Iterable[bytes]) -> list[bytes]:
    seen: dict[str, bytes] = {}
    for data in blobs:
        seen.setdefault(content_digest(data), data)
    return list(seen.values())


def recover_path_bytes(root: Path, path: str) -> list[bytes]:
    relative = relative_path(path)
    blobs: list[bytes] = []
    if (root / relative).is_file():
        _, file = resolve_pinned(root, relative)
        blobs.append(file.read_bytes())
    git = Git(root)
    if git.is_repository():
        index = git.text("--literal-pathspecs", "ls-files", "--stage", "-z", "--", relative)
        for entry in filter(None, index.split("\0")):
            metadata, indexed_path = entry.split("\t", 1)
            mode, oid, stage = metadata.split()
            if indexed_path == relative and mode in {"100644", "100755"} and stage == "0":
                blobs.append(git.read_blobs((oid,))[oid])
        history = git.text(
            "--literal-pathspecs",
            "log",
            "--all",
            "--reflog",
            "--full-history",
            "--format=%H",
            "--",
            relative,
        )
        for revision in dict.fromkeys(history.splitlines()):
            data = git.show_bytes(revision, relative)
            if data is not None:
                blobs.append(data)
    return _unique_blobs(blobs)


def _historical_blueprints(project: Project) -> list[Record]:
    return [record for record in project.list(BLUEPRINT_TYPE) if payload_field(record, "artifacts")]


def _resolve_blueprint_bytes(
    root: Path,
    contract: str,
    artifacts: Sequence[str],
    expected: str,
    mapped: dict[str, bytes],
    history: dict[str, list[bytes]],
) -> dict[str, bytes] | str:
    recovered: dict[str, list[bytes]] = {}
    missing: list[str] = []
    for path in artifacts:
        if path in mapped:
            recovered[path] = [mapped[path]]
            continue
        if path not in history:
            history[path] = recover_path_bytes(root, path)
        blobs = history[path]
        if not blobs:
            missing.append(path)
        recovered[path] = blobs
    if missing:
        return "missing:" + ",".join(missing)
    paths = artifacts
    combinations = 1
    for path in paths:
        combinations *= max(len(recovered[path]), 1)
    if combinations > _MAX_COMBINATIONS:
        return "ambiguous:too many historical combinations"
    matches: list[dict[str, bytes]] = []
    for combo in itertools.product(*(recovered[path] for path in paths)):
        contents = dict(zip(paths, combo, strict=True))
        if compute_contract_sha256(contract, contents) == expected:
            matches.append(contents)
    unique = {
        tuple(sorted((path, content_digest(data)) for path, data in item.items())): item
        for item in matches
    }
    if not unique:
        return "mismatch"
    if len(unique) > 1:
        return "ambiguous"
    return next(iter(unique.values()))


def _planning_system_milestone(project: Project) -> Record | None:
    live = [
        record
        for record in project.list("score:milestone")
        if record["subject"] == PLANNING_SYSTEM and not is_inactive(record["lifecycle_state"])
    ]
    if len(live) > 1:
        raise MigrationError("multiple current planning-system milestones")
    return live[0] if live else None


def _current_decisions(project: Project) -> Record | None:
    if ARTIFACT_TYPE not in project.schemas().types:
        return None
    record = project.find(ARTIFACT_TYPE, DECISIONS_SUBJECT)
    return record if record is not None and record["lifecycle_state"] == "active" else None


def _read_historical_blueprint(record: Record) -> tuple[Blueprint, tuple[str, ...]]:
    blueprint = read_blueprint(record)
    paths = tuple(relative_path(path) for path in blueprint.artifacts)
    if len(set(paths)) != len(paths):
        raise ArtifactError("duplicate pinned artifact path")
    return blueprint, paths


def _recover_blueprint_bytes(
    project: Project,
    root: Path,
    blueprint: Blueprint,
    paths: tuple[str, ...],
    by_path: dict[str, dict[str, str]],
    history: dict[str, list[bytes]],
) -> dict[str, bytes] | str:
    existing = {
        path: export(project, mapping["artifact"], by_id=True) for path, mapping in by_path.items()
    }
    return _resolve_blueprint_bytes(
        root, blueprint.contract, paths, blueprint.contract_sha256, existing, history
    )


def _locked_decisions(project: Project) -> bytes:
    milestone = _planning_system_milestone(project)
    if milestone is None:
        raise MigrationError("missing planning-system milestone")
    return extract_locked_input(milestone.get("body") or "").encode()


def _acceptance_refusals(project: Project, accepted: frozenset[str]) -> dict[str, str]:
    """Why each accepted blueprint cannot be left unpinned; an empty reason means it can."""
    refusals: dict[str, str] = {}
    hashes: dict[str, str] = {}
    for record_id in sorted(accepted):
        found = _attempt(partial(project.get, record_id, BLUEPRINT_TYPE))
        if isinstance(found, _Failure):
            refusals[record_id] = found.message
            continue
        if not is_superseded(found["lifecycle_state"]):
            refusals[record_id] = f"is {found['lifecycle_state']}, not superseded"
            continue
        read = _attempt(partial(read_blueprint, found))
        if isinstance(read, _Failure):
            refusals[record_id] = read.message
            continue
        refusals[record_id] = ""
        hashes[record_id] = read.contract_sha256
    if not hashes:
        return refusals
    referrers: dict[str, set[str]] = {record_id: set() for record_id in hashes}
    for record in project.records():
        relationships = dict(record["relationships"])
        if record["record_type"] == BLUEPRINT_TYPE:
            relationships.pop("supersedes", None)
        text = json.dumps(
            {**record, "relationships": relationships, "derived": None}, sort_keys=True, default=str
        )
        for record_id, digest in hashes.items():
            if record["id"] != record_id and (record_id in text or digest in text):
                referrers[record_id].add(record["id"])
    for record_id, found_in in referrers.items():
        if found_in:
            refusals[record_id] = "is referenced by " + ", ".join(sorted(found_in))
    return refusals


def inventory(
    project: Project, root: Path | None = None, accepted: frozenset[str] = frozenset()
) -> MigrationReport:
    project = replace(project, read_only=True)
    root = project.project_root if root is None else root
    report = MigrationReport(applied=False, backup=_retained_backup(project))
    tracked = _tracked_planning_files(root)
    report.tracked_paths = sorted(tracked)
    planned: dict[tuple[str, str], MappingPlan] = {}

    by_contract: dict[str, list[dict[str, str]]] = {}
    records = _attempt(partial(mapping_records, project))
    if isinstance(records, _Failure):
        report.conflicts.append(records.message)
        return report
    for mapping in records:
        by_contract.setdefault(mapping["contract_sha256"], []).append(mapping)
    history: dict[str, list[bytes]] = {}
    refusals = _acceptance_refusals(project, accepted) if accepted else {}
    unrecoverable: set[str] = set()

    for record in _historical_blueprints(project):
        read = _attempt(partial(_read_historical_blueprint, record))
        if isinstance(read, _Failure):
            report.unresolved.append(f"{record['id']}: {read.message}")
            continue
        blueprint, paths = read
        label = f"{record['id']} {blueprint.contract_sha256}"
        mappings = by_contract.get(blueprint.contract_sha256, [])
        by_path = {mapping["path"]: mapping for mapping in mappings}
        if len(by_path) != len(mappings) or by_path.keys() - set(paths):
            report.conflicts.append(f"{label}: duplicate or unexpected mapping paths")
            continue
        resolved = _attempt(
            partial(_recover_blueprint_bytes, project, root, blueprint, paths, by_path, history)
        )
        if isinstance(resolved, _Failure):
            report.conflicts.append(f"{label}: {resolved.message}")
            continue
        if isinstance(resolved, str):
            kind, _, detail = resolved.partition(":")
            if kind in {"missing", "mismatch"} and record["id"] in accepted:
                unrecoverable.add(record["id"])
                reason = refusals[record["id"]]
                if reason:
                    report.unresolved.append(f"{label}: cannot accept as unrecoverable: {reason}")
                else:
                    report.accepted_unrecoverable.append(label)
                continue
            if kind == "missing":
                report.missing_bytes.append(f"{label}: {detail}")
            elif kind == "ambiguous":
                report.unresolved.append(f"{label}: ambiguous history {detail}".rstrip())
            else:
                report.mismatches.append(f"{label}: bytes do not match the original contract")
            continue
        for path, data in resolved.items():
            key = (blueprint.contract_sha256, path)
            digest = content_digest(data)
            prior = planned.get(key)
            if prior is not None and prior.digest != digest:
                report.conflicts.append(f"{label} {path}: conflicting recovered bytes")
                continue
            mapping = by_path.get(path)
            if mapping is None:
                unsupported = _attempt(partial(publication_format, Path(path), data))
                if isinstance(unsupported, _Failure):
                    report.unresolved.append(f"{label} {path}: {unsupported.message}")
                    continue
            planned[key] = MappingPlan(
                contract_sha256=blueprint.contract_sha256,
                path=path,
                digest=digest,
                data=data,
                existing_artifact=mapping["artifact"] if mapping else None,
                existing_mapping=mapping["id"] if mapping else None,
            )

    for record_id in sorted(accepted - unrecoverable):
        reason = refusals.get(record_id) or "its bytes resolve or it lists no artifacts"
        report.unresolved.append(f"{record_id}: cannot accept as unrecoverable: {reason}")

    decisions = _attempt(partial(_locked_decisions, project))
    if isinstance(decisions, _Failure):
        report.unresolved.append(decisions.message)
    else:
        report.decisions_bytes = decisions
    if report.decisions_bytes is not None:
        current = _current_decisions(project)
        if current is not None:
            published = _attempt(partial(export, project, current["id"], by_id=True))
            if isinstance(published, _Failure):
                report.conflicts.append(f"planning-system-decisions: {published.message}")
            elif published != report.decisions_bytes:
                report.conflicts.append(
                    "planning-system-decisions already exists with different bytes"
                )
            else:
                report.planning_system_decisions = current["id"]

    report.mappings = [planned[key] for key in sorted(planned)]
    if report.ok:
        report.retirement_candidates = _retirement_candidates(root, tracked, report.mappings)
    return report


def _ensure_schema(project: Project) -> None:
    if {ARTIFACT_TYPE, MAPPING_TYPE} <= project.schemas().types.keys():
        return
    result = sync_store(open_backend(project.store_path))
    if result.get("status") != "synced":
        raise MigrationError(f"schema sync failed: {result}")


def _publish_bytes(
    project: Project, subject: str, path: Path, data: bytes, *, phase: str | None = None
) -> Record:
    for record in project.list(ARTIFACT_TYPE):
        if (
            record["subject"] == subject
            and payload_field(record, "digest") == content_digest(data)
            and export(project, record["id"], by_id=True) == data
        ):
            return record
    current = project.find(ARTIFACT_TYPE, subject)
    if current is not None and current["lifecycle_state"] == "active":
        return publish(project, subject, path, data, supersedes=current["id"], phase=phase)
    return publish(project, subject, path, data, phase=phase)


def apply_migration(
    project: Project, root: Path | None = None, accepted: frozenset[str] = frozenset()
) -> MigrationReport:
    if project.read_only:
        raise ReadOnlyStoreError(f"store opened read-only: {project.store_path}")
    root = project.project_root if root is None else root
    reader = replace(project, read_only=True)
    token = reader.change_token()
    report = inventory(reader, root, accepted)
    if not report.ok:
        return report
    if token != reader.change_token():
        report.unresolved.append("store changed during migration inventory; back up and retry")
        return report
    backup = report.backup
    needs_write = (
        any(item.existing_mapping is None for item in report.mappings)
        or report.planning_system_decisions is None
        or not {ARTIFACT_TYPE, MAPPING_TYPE} <= project.schemas().types.keys()
    )
    if needs_write and backup is None:
        report.unresolved.append("missing backup")
        report.backup = None
        return report
    if not needs_write:
        report.applied = True
        return report
    _ensure_schema(project)
    for item in report.mappings:
        if item.existing_mapping:
            continue
        record = _publish_bytes(project, artifact_subject(item.path), Path(item.path), item.data)
        project.create(
            record_type=MAPPING_TYPE,
            subject=mapping_subject(item.contract_sha256, item.path),
            payload={
                "contract_sha256": item.contract_sha256,
                "path": item.path,
                "artifact": record["id"],
            },
        )
    if report.decisions_bytes is None:
        raise MigrationError("planning-system locked input was not extracted")
    decisions_id = report.planning_system_decisions
    if decisions_id is None:
        decisions_id = _publish_bytes(
            project,
            DECISIONS_SUBJECT,
            Path("planning-system-decisions.md"),
            report.decisions_bytes,
        )["id"]
    verified = inventory(project, root, accepted)
    verified.applied = True
    verified.backup = backup
    if verified.planning_system_decisions != decisions_id:
        raise MigrationError("published planning-system-decisions could not be verified")
    return verified


def migrate_artifacts(
    project: Project,
    *,
    apply: bool,
    root: Path | None = None,
    accepted: frozenset[str] = frozenset(),
) -> MigrationReport:
    if apply:
        return apply_migration(project, root, accepted)
    return inventory(project, root, accepted)
