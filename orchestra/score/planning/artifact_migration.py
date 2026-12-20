"""Import historical path pins and the revised planning-system design."""

from __future__ import annotations

import hashlib
import itertools
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from orchestra.canon.backend import open_backend
from orchestra.canon.content import content_digest
from orchestra.canon.errors import StoreError
from orchestra.canon.payload_view import payload_field
from orchestra.canon.project import Project
from orchestra.canon.sections import body_section
from orchestra.canon.sync import sync_store
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.workspace import data_dir
from orchestra.score.planning.artifact_records import ARTIFACT_TYPE, publish
from orchestra.score.planning.artifacts import MAPPING_TYPE
from orchestra.score.planning.blueprint import (
    BLUEPRINT_TYPE,
    compute_contract_sha256,
    read_blueprint,
)
from orchestra.tools.artifacts import ArtifactError, relative_path
from orchestra.tools.errors import ToolError
from orchestra.tools.git import Git

PLANNING_SYSTEM = "planning-system"
DECISIONS_SUBJECT = "planning-system-decisions"
_HEADING = re.compile(r"^(#{1,6})([ \t]+.*)$")
_TRACKED_PREFIXES = (".orchestra/artifacts/", "docs/plans/")
_MAX_COMBINATIONS = 4096


class MigrationError(Exception):
    pass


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
    conflicts: list[str] = field(default_factory=list)
    mismatches: list[str] = field(default_factory=list)
    missing_bytes: list[str] = field(default_factory=list)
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
            "conflicts": list(self.conflicts),
            "mismatches": list(self.mismatches),
            "missing_bytes": list(self.missing_bytes),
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


def restore_heading_levels(text: str) -> str:
    levels = [len(match.group(1)) for line in text.splitlines() if (match := _HEADING.match(line))]
    if not levels:
        return text
    shift = min(levels) - 1
    if shift <= 0:
        return text
    restored: list[str] = []
    for line in text.splitlines():
        match = _HEADING.match(line)
        if match is None:
            restored.append(line)
            continue
        restored.append("#" * (len(match.group(1)) - shift) + match.group(2))
    ending = "\n" if text.endswith("\n") else ""
    return "\n".join(restored) + ending


def extract_locked_input(body: str) -> str:
    goal = body_section(body, "Goal")
    source = goal if goal.strip() else body
    lines = source.splitlines()
    start = 0
    for index, line in enumerate(lines):
        if _HEADING.match(line) or "Planning System" in line:
            start = index
            break
    extracted = "\n".join(lines[start:]).strip()
    if not extracted:
        raise MigrationError("planning-system milestone has no revised locked input")
    restored = restore_heading_levels(extracted + ("\n" if source.endswith("\n") else ""))
    if not restored.endswith("\n"):
        restored += "\n"
    return restored


def _retained_backup(project: Project) -> str | None:
    directory = data_dir(project) / "backups"
    if not directory.is_dir():
        return None
    backups = sorted(path for path in directory.iterdir() if path.is_file())
    return str(backups[-1]) if backups else None


def _git(root: Path) -> Git:
    return Git(root)


def _tracked_planning_files(root: Path) -> tuple[str, ...]:
    git = _git(root)
    if not git.is_repository():
        return ()
    result = git.run("ls-files", "-z")
    if result.returncode != 0:
        raise MigrationError(f"cannot list tracked files: {result.stderr.strip()}")
    paths = [path for path in result.stdout.split("\0") if path]
    return tuple(
        path
        for path in paths
        if path.startswith(_TRACKED_PREFIXES) or path in {".orchestra/artifacts", "docs/plans"}
    )


def _unique_blobs(blobs: Iterable[bytes]) -> list[bytes]:
    seen: dict[str, bytes] = {}
    for data in blobs:
        seen.setdefault(content_digest(data), data)
    return list(seen.values())


def recover_path_bytes(root: Path, path: str) -> list[bytes]:
    relative = relative_path(path)
    blobs: list[bytes] = []
    candidate = root / relative
    if candidate.is_file():
        blobs.append(candidate.read_bytes())
    git = _git(root)
    if git.is_repository():
        try:
            head = git.show_bytes("HEAD", relative)
        except ToolError:
            head = None
        if head is not None:
            blobs.append(head)
        log = git.run("log", "--all", "--pretty=format:%H", "--", relative)
        if log.returncode == 0:
            for revision in (line.strip() for line in log.stdout.splitlines() if line.strip()):
                try:
                    data = git.show_bytes(revision, relative)
                except ToolError:
                    data = None
                if data is not None:
                    blobs.append(data)
    return _unique_blobs(blobs)


def _historical_blueprints(project: Project) -> list[Record]:
    return [record for record in project.list(BLUEPRINT_TYPE) if payload_field(record, "artifacts")]


def _existing_mapping(project: Project, contract_sha256: str, path: str) -> Record | None:
    subject = mapping_subject(contract_sha256, path)
    found = project.find(MAPPING_TYPE, subject) if _has_mapping_type(project) else None
    if found is not None:
        return found
    for record in project.list(MAPPING_TYPE) if _has_mapping_type(project) else []:
        if (
            record["lifecycle_state"] == "active"
            and payload_field(record, "contract_sha256") == contract_sha256
            and payload_field(record, "path") == path
        ):
            return record
    return None


def _has_mapping_type(project: Project) -> bool:
    try:
        project.schemas().get(MAPPING_TYPE)
    except StoreError:
        return False
    return True


def _mapped_bytes(project: Project, record: Record) -> bytes:
    artifact_id = payload_field(record, "artifact")
    if not isinstance(artifact_id, str):
        raise StoreError("mapping is missing an artifact pin")
    artifact = project.get(artifact_id, ARTIFACT_TYPE)
    digest = payload_field(artifact, "digest")
    if not isinstance(digest, str):
        raise StoreError("mapped artifact has no content digest")
    data = project.read_content(digest)
    byte_count = payload_field(artifact, "byte_count")
    if type(byte_count) is not int or len(data) != byte_count:
        raise StoreError("mapped artifact has an incorrect byte count")
    return data


def _resolve_blueprint_bytes(
    root: Path, contract: str, artifacts: Sequence[str], expected: str
) -> dict[str, bytes] | str:
    recovered: dict[str, list[bytes]] = {}
    missing: list[str] = []
    for raw in artifacts:
        path = relative_path(raw)
        blobs = recover_path_bytes(root, path)
        if not blobs:
            missing.append(path)
        recovered[path] = blobs
    if missing:
        return "missing:" + ",".join(missing)
    paths = [relative_path(path) for path in artifacts]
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
    found = project.find("score:milestone", PLANNING_SYSTEM)
    if found is not None and found["lifecycle_state"] != "superseded":
        return found
    live = [
        record
        for record in project.list("score:milestone")
        if record["subject"] == PLANNING_SYSTEM and record["lifecycle_state"] != "superseded"
    ]
    return live[-1] if live else None


def _current_decisions(project: Project) -> Record | None:
    try:
        record = project.resolve(ARTIFACT_TYPE, DECISIONS_SUBJECT)
    except StoreError:
        return None
    return record if record["lifecycle_state"] == "active" else None


def inventory(project: Project, root: Path | None = None) -> MigrationReport:
    root = project.project_root if root is None else root
    report = MigrationReport(applied=False, backup=_retained_backup(project))
    tracked = set(_tracked_planning_files(root))
    planned: dict[tuple[str, str], MappingPlan] = {}
    verified_paths: set[str] = set()
    unverified_paths: set[str] = set()

    for record in _historical_blueprints(project):
        try:
            blueprint = read_blueprint(record)
        except StoreError as exc:
            report.unresolved.append(f"{record['id']}: {exc}")
            continue
        if not blueprint.artifacts:
            continue
        try:
            for raw in blueprint.artifacts:
                relative_path(raw)
        except ArtifactError as exc:
            report.unresolved.append(f"{record['id']}: {exc}")
            continue
        existing_ok = True
        existing_contents: dict[str, bytes] = {}
        for raw in blueprint.artifacts:
            path = relative_path(raw)
            mapping = _existing_mapping(project, blueprint.contract_sha256, path)
            if mapping is None:
                existing_ok = False
                break
            try:
                existing_contents[path] = _mapped_bytes(project, mapping)
            except StoreError as exc:
                report.conflicts.append(f"{blueprint.contract_sha256} {path}: {exc}")
                existing_ok = False
                unverified_paths.add(path)
                break
        if existing_ok and existing_contents:
            computed = compute_contract_sha256(blueprint.contract, existing_contents)
            if computed != blueprint.contract_sha256:
                report.mismatches.append(
                    f"{record['id']}: mapped bytes do not match {blueprint.contract_sha256}"
                )
                unverified_paths.update(existing_contents)
                continue
            for path, data in existing_contents.items():
                mapping = _existing_mapping(project, blueprint.contract_sha256, path)
                planned[(blueprint.contract_sha256, path)] = MappingPlan(
                    contract_sha256=blueprint.contract_sha256,
                    path=path,
                    digest=content_digest(data),
                    data=data,
                    existing_artifact=None
                    if mapping is None
                    else str(payload_field(mapping, "artifact")),
                    existing_mapping=None if mapping is None else mapping["id"],
                )
                verified_paths.add(path)
            continue

        resolved = _resolve_blueprint_bytes(
            root, blueprint.contract, blueprint.artifacts, blueprint.contract_sha256
        )
        if isinstance(resolved, str):
            kind, _, detail = resolved.partition(":")
            label = f"{record['id']} {blueprint.contract_sha256}"
            if kind == "missing":
                report.missing_bytes.append(f"{label}: {detail}")
            elif kind == "ambiguous":
                report.unresolved.append(f"{label}: ambiguous history {detail}".rstrip())
            else:
                report.mismatches.append(
                    f"{label}: recovered bytes do not match the original contract"
                )
            unverified_paths.update(relative_path(path) for path in blueprint.artifacts)
            continue
        for path, data in resolved.items():
            key = (blueprint.contract_sha256, path)
            digest = content_digest(data)
            prior = planned.get(key)
            if prior is not None and prior.digest != digest:
                report.conflicts.append(
                    f"{blueprint.contract_sha256} {path}: conflicting recovered bytes"
                )
                continue
            mapping = _existing_mapping(project, blueprint.contract_sha256, path)
            if mapping is not None:
                try:
                    stored = _mapped_bytes(project, mapping)
                except StoreError as exc:
                    report.conflicts.append(f"{blueprint.contract_sha256} {path}: {exc}")
                    continue
                if stored != data:
                    report.conflicts.append(
                        f"{blueprint.contract_sha256} {path}: stored mapping disagrees with recovered bytes"
                    )
                    continue
            planned[key] = MappingPlan(
                contract_sha256=blueprint.contract_sha256,
                path=path,
                digest=digest,
                data=data,
                existing_artifact=None
                if mapping is None
                else str(payload_field(mapping, "artifact")),
                existing_mapping=None if mapping is None else mapping["id"],
            )
            verified_paths.add(path)

    milestone = _planning_system_milestone(project)
    if milestone is None:
        report.unresolved.append("missing planning-system milestone")
    else:
        try:
            report.decisions_bytes = extract_locked_input(str(milestone.get("body") or "")).encode()
        except MigrationError as exc:
            report.unresolved.append(str(exc))
        current = _current_decisions(project)
        if current is not None:
            report.planning_system_decisions = current["id"]
            if report.decisions_bytes is not None:
                digest = payload_field(current, "digest")
                stored = project.read_content(digest) if isinstance(digest, str) else b""
                if stored != report.decisions_bytes:
                    report.conflicts.append(
                        "planning-system-decisions already exists with different bytes"
                    )

    report.mappings = [planned[key] for key in sorted(planned)]
    report.retirement_candidates = sorted(
        path for path in tracked if path in verified_paths and path not in unverified_paths
    )
    return report


def _ensure_schema(project: Project) -> None:
    current = project.schemas().versions.get("score")
    if current == "2.14.0" and _has_mapping_type(project):
        return
    result = sync_store(open_backend(project.store_path))
    if result.get("status") != "synced":
        raise MigrationError(f"schema sync failed: {result}")


def _publish_bytes(
    project: Project, subject: str, path: Path, data: bytes, *, phase: str | None = None
) -> Record:
    current = None
    try:
        current = project.resolve(ARTIFACT_TYPE, subject)
    except StoreError:
        current = None
    if current is not None and current["lifecycle_state"] == "active":
        digest = payload_field(current, "digest")
        if digest == content_digest(data):
            return current
        return publish(project, subject, path, data, supersedes=current["id"], phase=phase)
    return publish(project, subject, path, data, phase=phase)


def apply_migration(project: Project, root: Path | None = None) -> MigrationReport:
    root = project.project_root if root is None else root
    report = inventory(project, root)
    backup = _retained_backup(project)
    if backup is None:
        report.unresolved.append("missing backup")
        report.backup = None
        return report
    report.backup = backup
    if not report.ok:
        return report
    _ensure_schema(project)
    published: dict[tuple[str, str], str] = {}
    by_path: dict[str, list[MappingPlan]] = {}
    for item in report.mappings:
        by_path.setdefault(item.path, []).append(item)
    for path, items in by_path.items():
        subject = artifact_subject(path)
        for item in items:
            if item.existing_artifact:
                published[(item.contract_sha256, item.path)] = item.existing_artifact
                continue
            record = _publish_bytes(project, subject, Path(path), item.data)
            published[(item.contract_sha256, item.path)] = record["id"]
    for item in report.mappings:
        if item.existing_mapping:
            continue
        artifact_id = published[(item.contract_sha256, item.path)]
        project.create(
            record_type=MAPPING_TYPE,
            subject=mapping_subject(item.contract_sha256, item.path),
            payload={
                "contract_sha256": item.contract_sha256,
                "path": item.path,
                "artifact": artifact_id,
            },
        )
    if report.decisions_bytes is None:
        raise MigrationError("planning-system locked input was not extracted")
    decisions = _publish_bytes(
        project,
        DECISIONS_SUBJECT,
        Path("planning-system-decisions.md"),
        report.decisions_bytes,
    )
    verified = inventory(project, root)
    verified.applied = True
    verified.backup = backup
    verified.planning_system_decisions = decisions["id"]
    verified.decisions_bytes = report.decisions_bytes
    return verified


def migrate_artifacts(
    project: Project, *, apply: bool, root: Path | None = None
) -> MigrationReport:
    if apply:
        return apply_migration(project, root)
    return inventory(project, root)
