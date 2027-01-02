"""Discover worktree environments and run guarded phase lifecycle actions."""

from __future__ import annotations

import hashlib
import os
import re
import stat
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import TypeAdapter

from dashboard.backend.server.service import WriteError
from orchestra.canon.errors import StoreError
from orchestra.canon.lifecycle import OPEN_STAGED_STATES, is_inactive
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.dev.paths import (
    AssignedWorktree,
    PathError,
    environment_dir,
    environment_id,
)
from orchestra.conductor.dev.runtime import DevError, DevRuntime
from orchestra.conductor.dev.store import DATA_DIR, metadata_path, read_metadata
from orchestra.conductor.dev.types import EnvironmentStatus
from orchestra.conductor.landing.landing import (
    LandingPlaceError,
    phase_place,
    task_branch,
    task_worktree,
)
from orchestra.conductor.tasks.assignment import ASSIGNMENT, task_assignment
from orchestra.config.project_config import (
    DevConfig,
    ProjectConfigError,
    load_project_config_at_revision,
)
from orchestra.score.lookups import current_phases
from orchestra.score.planning.phase import read_phase
from orchestra.score.planning.work_item import (
    WORK_ITEM_TYPE,
    read_work_item,
    readable_work_items,
)
from orchestra.tools.cli_tool import process_ownership_supported
from orchestra.tools.errors import ToolError
from orchestra.tools.git import Git, ListedWorktree
from orchestra.tools.sandbox import probe_sandbox
from orchestra.views.read.store import catalog_records

Availability = Literal["available", "unavailable", "removed", "replaced", "unknown"]
Kind = Literal["primary", "phase", "task", "detached", "unknown"]
OwnerClass = Literal["human", "job", "none", "unknown"]
ActionName = Literal["start", "stop", "restart"]

_SECRET = re.compile(
    r"(?i)(authorization\s*[:=]\s*\S+|bearer\s+\S+|password\s*[:=]\s*\S+|"
    r"api[_-]?key\s*[:=]\s*\S+|token\s*[:=]\s*\S+|secret\s*[:=]\s*\S+)"
)
_ACTIONS: dict[str, threading.Lock] = {}
_ACTIONS_GUARD = threading.Lock()
_LOG_LIMIT = 200
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_DICT = TypeAdapter(dict[str, object])
_LIST = TypeAdapter(list[object])


@dataclass(frozen=True)
class DirectoryIdentity:
    device: int
    inode: int


@dataclass(frozen=True)
class BoundTarget:
    path: Path
    kind: Kind
    current: bool
    effort: str
    phase: str
    task: str
    branch: str
    identity: DirectoryIdentity | None
    availability: Availability
    reason: str


@dataclass(frozen=True)
class TrustedPolicy:
    revision: str
    config: DevConfig | None
    reason: str


def trusted_policy(project: Project) -> TrustedPolicy:
    try:
        primary = Git(project.project_root).primary_checkout()
        git = Git(primary)
        head = git.head()
        blob = git.show_bytes(head, "orchestra.toml")
        if blob is None:
            return TrustedPolicy("", None, "committed project policy is missing")
        loaded = load_project_config_at_revision(primary, head)
    except (ProjectConfigError, ToolError, OSError) as error:
        raise WriteError(f"cannot read trusted project policy: {error}", 500) from error
    revision = hashlib.sha256(head.encode() + blob).hexdigest()
    if loaded.dev is None:
        return TrustedPolicy(revision, None, "missing trusted [dev] policy")
    return TrustedPolicy(revision, loaded.dev, "")


def list_environments(project: Project) -> dict[str, object]:
    policy = trusted_policy(project)
    host = _host_status()
    try:
        records = catalog_records(project)
    except (StoreError, OSError, ValueError) as error:
        raise WriteError(f"cannot read project records: {error}", 500) from error
    try:
        trees = _listed_worktrees(project.project_root)
        primary = Git(project.project_root).primary_checkout().resolve()
        common = Git(project.project_root).common_dir()
    except (ToolError, OSError) as error:
        raise WriteError(f"cannot list project worktrees: {error}", 500) from error
    claims = _record_claims(project, records)
    environments: list[dict[str, object]] = []
    seen: set[Path] = set()
    for tree in trees:
        try:
            row = _environment_row(tree, primary, common, claims, policy, host)
        except (DevError, OSError, PathError, ToolError, ValueError) as error:
            row = _broken_row(tree, str(error))
        environments.append(row)
        seen.add(_claim_key(tree.path))
    for path, claim in claims.items():
        if _claim_key(path) in seen:
            continue
        if not _in_project(project, path):
            continue
        environments.append(_missing_claim_row(path, claim, policy, host))
    environments.sort(key=lambda item: str(item.get("worktree", "")))
    return {
        "policy_revision": policy.revision,
        "policy": "trusted" if policy.config is not None else "missing",
        "reason": policy.reason,
        "host": host,
        "environments": environments,
    }


def environment_logs(project: Project, target_id: str, service: str | None) -> dict[str, object]:
    row, runtime, _policy = _resolve_target(project, target_id)
    if row["availability"] != "available":
        raise WriteError(str(row.get("reason") or "environment is unavailable"), 409)
    if service is not None and (not service or "/" in service or service.startswith(".")):
        raise WriteError("unknown service", 404)
    try:
        chunks = runtime.inspect_logs(service)
    except DevError as error:
        message = str(error)
        status = 404 if message.startswith("unknown service") else 409
        raise WriteError(message, status) from error
    return {
        "id": target_id,
        "generation": row["generation"],
        "chunks": [{"service": chunk.service, "text": _redact(chunk.text)} for chunk in chunks],
    }


def run_action(
    project: Project,
    target_id: str,
    *,
    action: str,
    generation: str,
    policy_revision: str,
    confirm: bool,
    controls: bool,
) -> dict[str, object]:
    if not controls:
        raise WriteError("environment controls are disabled", 403)
    if action not in {"start", "stop", "restart"}:
        raise WriteError("unknown environment action", 400)
    lock = _action_lock(target_id)
    if not lock.acquire(blocking=False):
        raise WriteError("environment is busy", 409)
    try:
        row, runtime, policy = _resolve_target(project, target_id)
        _revalidate(row, action, generation, policy_revision, policy)
        if action == "stop" and not confirm:
            raise WriteError("stopping services requires confirmation", 400)
        if action == "stop" and row.get("state") not in {"healthy", "starting", "failed"}:
            raise WriteError("environment is not running", 409)
        try:
            if action == "start":
                status = runtime.up()
            elif action == "stop":
                status = runtime.down()
            else:
                status = runtime.restart()
        except DevError as error:
            raise WriteError(str(error), 409) from error
        match = next(
            (
                item
                for item in _environment_rows(list_environments(project))
                if item.get("id") == target_id
            ),
            None,
        )
        return {
            "id": target_id,
            "action": action,
            "state": status.state,
            "generation": _generation(Path(str(row["worktree"]))),
            "health": _health(status),
            "environment": row if match is None else match,
        }
    finally:
        lock.release()


def _resolve_target(
    project: Project, target_id: str
) -> tuple[dict[str, object], DevRuntime, TrustedPolicy]:
    listing = list_environments(project)
    policy = trusted_policy(project)
    for item in _environment_rows(listing):
        if item.get("id") == target_id:
            path = Path(str(item["worktree"]))
            assigned = None
            if path.exists():
                assigned = AssignedWorktree.capture(path)
            runtime = DevRuntime(
                path,
                owner="human",
                confine=True,
                config=policy.config,
                assigned=assigned,
            )
            return item, runtime, policy
    raise WriteError("unknown environment", 404)


def _revalidate(
    row: Mapping[str, object],
    action: str,
    generation: str,
    policy_revision: str,
    policy: TrustedPolicy,
) -> None:
    if policy.config is None:
        raise WriteError(policy.reason or "missing trusted [dev] policy", 409)
    if policy.revision != policy_revision:
        raise WriteError("trusted policy revision changed", 409)
    if row.get("availability") != "available":
        raise WriteError(str(row.get("reason") or "environment is unavailable"), 409)
    if row.get("kind") != "phase" or row.get("current") is not True:
        raise WriteError("only a current human-owned phase runtime can be controlled", 403)
    if row.get("owner_class") == "job":
        raise WriteError("delivery-owned environments are read-only", 403)
    if row.get("generation") != generation:
        raise WriteError("environment generation is stale", 409)
    actions = row.get("actions")
    if not isinstance(actions, list) or not actions:
        raise WriteError("environment has no allowed actions", 403)
    if action not in actions:
        raise WriteError("environment action is not allowed", 409)
    path = Path(str(row["worktree"]))
    identity = row.get("identity")
    if not path.exists():
        raise WriteError("worktree is missing", 409)
    found = os.lstat(path)
    pinned = _string_dict(identity)
    if pinned is None or (found.st_dev, found.st_ino) != (
        pinned.get("device"),
        pinned.get("inode"),
    ):
        raise WriteError("worktree was replaced", 409)


def _string_dict(value: object) -> dict[str, object] | None:
    if not isinstance(value, dict):
        return None
    return _DICT.validate_python(value)


def _environment_rows(listing: Mapping[str, object]) -> list[dict[str, object]]:
    rows = _LIST.validate_python(listing.get("environments"))
    found: list[dict[str, object]] = []
    for item in rows:
        row = _string_dict(item)
        if row is not None:
            found.append(row)
    return found


def _listed_worktrees(root: Path) -> tuple[ListedWorktree, ...]:
    return Git(root).worktrees()


def _claim_key(path: Path) -> Path:
    return path.resolve() if path.exists() else path


def _claim_path(project: Project, raw: str) -> Path:
    path = Path(raw)
    if not path.is_absolute():
        path = project.project_root / path
    return path


def _in_project(project: Project, path: Path) -> bool:
    root = project.project_root.resolve()
    candidate = path.resolve() if path.exists() else path
    return candidate == root or candidate.is_relative_to(root)


def _record_claims(project: Project, records: list[Record]) -> dict[Path, BoundTarget]:
    claims: dict[Path, list[BoundTarget]] = {}
    phases = current_phases(records)
    assignments = [record for record in records if record["record_type"] == ASSIGNMENT]
    for record in phases.values():
        if is_inactive(record["lifecycle_state"]):
            continue
        phase = read_phase(record)
        try:
            place = phase_place(phase, project.project_root)
        # nosemgrep: orchestra.fail-loud-except -- a phase with no landing section has no worktree to bind
        except LandingPlaceError:
            continue
        path = place.worktree
        current = record["lifecycle_state"] in OPEN_STAGED_STATES
        claims.setdefault(_claim_key(path), []).append(
            BoundTarget(
                path,
                "phase",
                current,
                phase.effort,
                phase.subject,
                "",
                place.branch,
                None,
                "unknown",
                "",
            )
        )
    for record in readable_work_items(records):
        if record["record_type"] != WORK_ITEM_TYPE:
            continue
        item = read_work_item(record)
        if is_inactive(record["lifecycle_state"]):
            continue
        if not item.phase or item.phase not in phases:
            continue
        if is_inactive(phases[item.phase]["lifecycle_state"]):
            continue
        phase = read_phase(phases[item.phase])
        assigned = task_assignment(record, assignments)
        if item.write_root:
            path = _claim_path(project, item.write_root)
        elif assigned is not None and assigned.write_root:
            path = _claim_path(project, assigned.write_root)
        else:
            try:
                place = phase_place(phase, project.project_root)
            # nosemgrep: orchestra.fail-loud-except -- a phase with no landing section has no worktree to bind
            except LandingPlaceError:
                continue
            path = task_worktree(place, phase.subject, item.subject)
        current = record["lifecycle_state"] in OPEN_STAGED_STATES
        claims.setdefault(_claim_key(path), []).append(
            BoundTarget(
                path,
                "task",
                current,
                item.effort,
                item.phase,
                item.subject,
                task_branch(item.phase, item.subject),
                None,
                "unknown",
                "",
            )
        )
    unique: dict[Path, BoundTarget] = {}
    for path, found in claims.items():
        if len(found) != 1:
            unique[path] = BoundTarget(
                path,
                "unknown",
                False,
                "",
                "",
                "",
                "",
                None,
                "unknown",
                "worktree assignment is not unique",
            )
            continue
        unique[path] = found[0]
    return unique


def _environment_row(
    tree: ListedWorktree,
    primary: Path,
    common: Path,
    claims: Mapping[Path, BoundTarget],
    policy: TrustedPolicy,
    host: Mapping[str, object],
) -> dict[str, object]:
    path = tree.path
    exists = path.exists()
    identity = _identity(path) if exists else None
    availability: Availability = "available"
    reason = ""
    if tree.prunable and exists:
        availability = "replaced"
        reason = "worktree was replaced"
    elif tree.prunable or not exists:
        availability = "removed"
        reason = "worktree is missing"
    else:
        if Git(path).common_dir() != common:
            availability = "unknown"
            reason = "worktree belongs to another repository"
        elif path.resolve() != path:
            availability = "replaced"
            reason = "worktree path is not pinned"
    claim = claims.get(_claim_key(path))
    kind: Kind
    resolved = path.resolve() if exists else path
    if resolved == primary:
        kind = "primary"
    elif tree.detached:
        kind = "detached" if claim is None else claim.kind
    elif claim is None:
        kind = "unknown"
    else:
        kind = claim.kind
    if claim is not None and claim.kind == "unknown":
        availability = "unknown"
        reason = claim.reason
    if policy.config is None:
        availability = "unavailable" if availability == "available" else availability
        reason = reason or policy.reason
    if host.get("ownership") is not True and availability == "available":
        availability = "unavailable"
        reason = str(host.get("reason") or "process ownership is unavailable")
    status, metadata, evidence = _observe(path, policy.config, availability)
    owner = _owner_class(status, metadata)
    generation = _generation_from(path, metadata)
    actions = _allowed_actions(kind, claim, availability, owner, status, policy, host)
    preview = _preview_url(status)
    setup_error = _setup_error(status, metadata)
    if not reason and status is not None and status.state == "failed" and setup_error:
        reason = _concise_setup_error(setup_error)
    row: dict[str, object] = {
        "id": environment_id(path),
        "generation": generation,
        "kind": kind,
        "current": True if claim is None else claim.current,
        "branch": tree.branch or (claim.branch if claim is not None else ""),
        "worktree": str(path),
        "effort": "" if claim is None else claim.effort,
        "phase": "" if claim is None else claim.phase,
        "task": "" if claim is None else claim.task,
        "owner_class": owner,
        "seed": status.seed
        if status is not None
        else (policy.config.seed if policy.config else ""),
        "state": status.state if status is not None else "unknown",
        "health": _health(status) if status is not None else "unknown",
        "availability": availability,
        "reason": reason,
        "actions": actions,
        "identity": None
        if identity is None
        else {"device": identity.device, "inode": identity.inode},
        "services": []
        if status is None
        else [
            {"name": service.name, "health": service.health, "url": _safe_url(service.url)}
            for service in status.services
        ],
    }
    if preview:
        row["preview_url"] = preview
    row.update(evidence)
    if "stop" in actions:
        row["stop_disclosure"] = (
            "Stopping services keeps disposable environment data in this worktree."
        )
    if claim is not None and not claim.current:
        row["current"] = False
    return row


def _missing_claim_row(
    path: Path,
    claim: BoundTarget,
    policy: TrustedPolicy,
    host: Mapping[str, object],
) -> dict[str, object]:
    availability: Availability = "removed" if not path.exists() else "unknown"
    reason = (
        "worktree was removed"
        if availability == "removed"
        else "recorded worktree is not a registered Git worktree"
    )
    if policy.config is None:
        reason = policy.reason or reason
    _ = host
    return {
        "id": environment_id(path),
        "generation": "removed",
        "kind": claim.kind,
        "current": claim.current,
        "branch": claim.branch,
        "worktree": str(path),
        "effort": claim.effort,
        "phase": claim.phase,
        "task": claim.task,
        "owner_class": "none",
        "seed": policy.config.seed if policy.config else "",
        "state": "unknown",
        "health": "unknown",
        "availability": availability,
        "reason": reason,
        "actions": [],
        "identity": None,
        "services": [],
    }


def _broken_row(tree: ListedWorktree, reason: str) -> dict[str, object]:
    return {
        "id": environment_id(tree.path),
        "generation": "unknown",
        "kind": "unknown",
        "current": False,
        "branch": tree.branch or "",
        "worktree": str(tree.path),
        "effort": "",
        "phase": "",
        "task": "",
        "owner_class": "unknown",
        "seed": "",
        "state": "unknown",
        "health": "unknown",
        "availability": "unavailable",
        "reason": reason,
        "actions": [],
        "identity": None,
        "services": [],
    }


def _observe(
    path: Path, config: DevConfig | None, availability: Availability
) -> tuple[EnvironmentStatus | None, JsonObject | None, dict[str, object]]:
    evidence: dict[str, object] = {}
    if availability != "available" or config is None or not path.exists():
        return None, None, evidence
    assigned = AssignedWorktree.capture(path)
    runtime = DevRuntime(path, owner="human", confine=True, config=config, assigned=assigned)
    status = runtime.inspect()
    root = environment_dir(path)
    metadata: JsonObject | None = None
    if metadata_path(root).is_file():
        metadata = read_metadata(root)
    if metadata is not None:
        last = metadata.get("last_activity")
        if isinstance(last, int | float):
            evidence["elapsed_s"] = max(0, int(time.time() - float(last)))
        if "confine" in metadata:
            evidence["sandbox"] = bool(metadata.get("confine"))
        data = root / DATA_DIR
        if data.is_dir():
            evidence["database_isolated"] = True
        unresolved = metadata.get("unresolved")
        if isinstance(unresolved, list):
            evidence["cleanup"] = [str(item) for item in unresolved]
    return status, metadata, evidence


def _allowed_actions(
    kind: Kind,
    claim: BoundTarget | None,
    availability: Availability,
    owner: OwnerClass,
    status: EnvironmentStatus | None,
    policy: TrustedPolicy,
    host: Mapping[str, object],
) -> list[str]:
    if (
        kind != "phase"
        or claim is None
        or not claim.current
        or availability != "available"
        or owner == "job"
        or policy.config is None
        or host.get("sandbox") is not True
        or host.get("ownership") is not True
    ):
        return []
    state = status.state if status is not None else "stopped"
    if state in {"healthy", "starting"}:
        return ["stop", "restart"]
    return ["start"]


def _setup_error(status: EnvironmentStatus | None, metadata: JsonObject | None) -> str:
    if status is not None and status.error:
        return status.error
    if metadata is not None and isinstance(metadata.get("error"), str):
        return str(metadata.get("error"))
    return ""


def _concise_setup_error(error: str) -> str:
    lines = [line.strip() for line in error.splitlines() if line.strip()]
    for line in reversed(lines):
        if line.startswith(("Traceback", "File ", "~", "^", "The above exception")):
            continue
        return line
    return error.strip()


def _owner_class(status: EnvironmentStatus | None, metadata: JsonObject | None) -> OwnerClass:
    owner = ""
    if metadata is not None and isinstance(metadata.get("owner"), str):
        owner = str(metadata.get("owner"))
    elif status is not None and metadata is not None:
        owner = status.owner
    if not owner:
        return "none"
    if owner == "human":
        return "human"
    if owner.startswith("job:"):
        return "job"
    return "unknown"


def _generation(path: Path) -> str:
    root = environment_dir(path)
    metadata = None
    if metadata_path(root).is_file():
        metadata = read_metadata(root)
    return _generation_from(path, metadata)


def _generation_from(path: Path, metadata: JsonObject | None) -> str:
    if metadata is None:
        identity = _identity(path)
        token = "stopped"
        if identity is not None:
            token = f"stopped:{identity.device}:{identity.inode}"
        return token
    generation = metadata.get("generation")
    return str(generation) if isinstance(generation, str) and generation else "unknown"


def _identity(path: Path) -> DirectoryIdentity | None:
    if not path.exists():
        return None
    found = os.lstat(path)
    if not stat.S_ISDIR(found.st_mode):
        return None
    return DirectoryIdentity(found.st_dev, found.st_ino)


def _health(status: EnvironmentStatus | None) -> str:
    if status is None:
        return "unknown"
    if status.state != "healthy":
        return status.state
    if status.services and all(service.health == "healthy" for service in status.services):
        return "healthy"
    if any(service.health == "failed" for service in status.services):
        return "failed"
    return status.state


def _preview_url(status: EnvironmentStatus | None) -> str:
    if status is None or status.state != "healthy":
        return ""
    return _safe_url(status.preview_url)


def _safe_url(url: str) -> str:
    if not url:
        return ""
    parsed = urlsplit(url)
    host = parsed.hostname
    if parsed.scheme not in {"http", "https"} or host not in _LOOPBACK_HOSTS:
        return ""
    return url


def _redact(text: str) -> str:
    return _SECRET.sub("[redacted]", text)[: _LOG_LIMIT * 200]


def _host_status() -> dict[str, object]:
    probe = probe_sandbox()
    ownership = process_ownership_supported()
    reason = ""
    if not ownership:
        reason = "process ownership requires a Linux host with a readable /proc"
    elif not probe.available:
        reason = probe.reason or "sandbox is unavailable"
    return {
        "ownership": ownership,
        "sandbox": probe.available,
        "reason": reason,
    }


def _action_lock(target_id: str) -> threading.Lock:
    with _ACTIONS_GUARD:
        lock = _ACTIONS.get(target_id)
        if lock is None:
            lock = threading.Lock()
            _ACTIONS[target_id] = lock
        return lock
