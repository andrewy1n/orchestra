"""`orchestra close`: act on a landed phase only after its pull request merges."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from orchestra.canon import record_payload
from orchestra.canon.errors import StoreError
from orchestra.canon.project import Project
from orchestra.canon.record import normalize_body
from orchestra.canon.sections import body_sections
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.validation import ValidationError
from orchestra.conductor.landing.landing import (
    LANDING,
    LandingPlace,
    latest_landing,
    phase_place,
    repair_branch_prefix,
    repair_worktrees,
    task_branch,
    task_worktree,
)
from orchestra.score.planning.blueprint import current_blueprint
from orchestra.score.planning.phase import Phase, current_phase_model
from orchestra.tools import Git, ToolError


class CloseError(RuntimeError):
    """The phase cannot be assessed for close; the message names what to fix."""


class PullRequestStates(Protocol):
    def pull_request_state(self, number: int) -> tuple[str, str]: ...


@dataclass(frozen=True)
class CloseResult:
    phase: str
    number: int
    url: str
    state: str
    head_sha: str
    ready: bool
    refusals: tuple[str, ...]
    message: str
    actions: tuple[str, ...] = ()


@dataclass(frozen=True)
class CloseReport:
    results: tuple[CloseResult, ...]
    errors: tuple[str, ...]
    all_phases: bool

    @classmethod
    def from_outcomes(
        cls, outcomes: tuple[CloseResult | str, ...], *, all_phases: bool
    ) -> CloseReport:
        return cls(
            results=tuple(item for item in outcomes if not isinstance(item, str)),
            errors=tuple(item for item in outcomes if isinstance(item, str)),
            all_phases=all_phases,
        )

    @property
    def refused(self) -> bool:
        return any(item.refusals for item in self.results)

    @property
    def ok(self) -> bool:
        return not self.errors and not self.refused

    @property
    def diagnostics(self) -> tuple[str, ...]:
        refusals = tuple(line for item in self.results for line in item.refusals)
        return refusals + self.errors

    @property
    def exit_code(self) -> int:
        if self.errors:
            return 2
        return 1 if self.refused else 0


def close_phase(
    project: Project,
    repo: Path,
    phase: str,
    states: PullRequestStates,
    cwd: Path | None = None,
) -> CloseResult:
    landing = latest_landing(project.records(), phase)
    if landing is None:
        raise CloseError(f"no landing record for phase {phase!r}; run orchestra land first")
    number = landing.number
    url = landing.url
    state, head_sha = states.pull_request_state(number)
    if state != "MERGED":
        message = f"pull request {number} is {state}; close waits for the merge"
        return CloseResult(phase, number, url, state, head_sha, False, (), message)
    current = _current_phase(project, phase)
    place = phase_place(current, repo)
    refusals = _refusals(place, phase, head_sha, cwd)
    if refusals:
        message = f"pull request {number} is MERGED; close refused"
        return CloseResult(phase, number, url, state, head_sha, False, refusals, message)
    actions = _apply(project, place, current, repo)
    if actions:
        message = f"pull request {number} is MERGED; phase {phase} closed"
    else:
        message = f"pull request {number} is MERGED; phase {phase} has nothing left to do"
    return CloseResult(phase, number, url, state, head_sha, True, (), message, actions)


def landed_phases(project: Project) -> tuple[str, ...]:
    seen: dict[str, None] = {}
    for record in project.list(LANDING):
        phase = record_payload(record).get("phase")
        if isinstance(phase, str) and phase:
            seen.setdefault(phase)
    return tuple(seen)


def _current_phase(project: Project, phase: str) -> Phase:
    current = current_phase_model(phase, project.records())
    if current is None:
        raise StoreError(f"unknown record: no score:phase with subject {phase!r}")
    return current


def pending_close(project: Project, repo: Path, phase: str) -> bool:
    current = _current_phase(project, phase)
    if current.record["lifecycle_state"] != "done":
        return True
    place = phase_place(current, repo)
    if place.worktree.is_dir() or task_worktrees(place, phase) or repair_worktrees(place, phase):
        return True
    git = Git(place.repo)
    return (
        git.branch_tip(place.branch) is not None
        or bool(git.branches(task_branch(phase, "")))
        or bool(git.branches(repair_branch_prefix(phase)))
    )


def close_all(
    project: Project,
    repo: Path,
    states: PullRequestStates,
    cwd: Path | None = None,
) -> tuple[CloseResult | str, ...]:
    """Close every landed phase that still has work to close; a failure becomes a message."""
    results: list[CloseResult | str] = []
    for phase in landed_phases(project):
        try:
            if not pending_close(project, repo, phase):
                continue
            results.append(close_phase(project, repo, phase, states, cwd))
        except (
            CloseError,
            StoreError,
            ToolError,
            RuntimeError,
            OSError,
            ValueError,
            ValidationError,
        ) as error:
            results.append(f"{phase}: {error}")
    return tuple(results)


def task_worktrees(place: LandingPlace, phase: str) -> tuple[Path, ...]:
    pattern = task_worktree(place, phase, "*")
    if not pattern.parent.is_dir():
        return ()
    return tuple(sorted(path for path in pattern.parent.glob(pattern.name) if path.is_dir()))


def _refusals(place: LandingPlace, phase: str, head_sha: str, cwd: Path | None) -> tuple[str, ...]:
    refusals: list[str] = []
    trees = [place.worktree, *task_worktrees(place, phase), *repair_worktrees(place, phase)]
    here = cwd.resolve() if cwd is not None else None
    for tree in trees:
        if not tree.is_dir():
            continue
        if here is not None and (here == tree.resolve() or tree.resolve() in here.parents):
            refusals.append(
                f"worktree {tree} holds the current directory {here}; "
                "run close from the main checkout"
            )
        if Git(tree).status_porcelain():
            refusals.append(f"worktree {tree} has uncommitted changes")
    git = Git(place.repo)
    phase_branch = place.branch
    tip = git.branch_tip(phase_branch)
    if tip is not None and tip != head_sha:
        refusals.append(
            f"branch {phase_branch} tip {tip[:12]} differs from "
            f"the merged pull request head {head_sha[:12]}"
        )
    reference = tip or head_sha
    child_branches = [
        *git.branches(task_branch(phase, "")),
        *git.branches(repair_branch_prefix(phase)),
    ]
    for branch in child_branches:
        child_tip = git.branch_tip(branch)
        if child_tip is None:
            continue
        try:
            contained = git.is_ancestor(child_tip, reference)
        except ToolError as error:
            refusals.append(f"branch {branch} cannot be checked against {phase_branch}: {error}")
            continue
        if not contained:
            refusals.append(f"branch {branch} has commits not in {phase_branch}")
    return tuple(refusals)


_TRANSITIONS = {"planned": ("in_progress", "done"), "in_progress": ("done",)}
_ARCHITECTURE_SECTION = "Architecture Updates"
_ARCHITECTURE_TYPES = frozenset(
    {
        "composer:component",
        "composer:interface",
        "composer:architecture-decision",
        "score:standing-constraint",
    }
)
_ARCHITECTURE_OPS = frozenset({"create", "supersede"})
_UPDATE_FIELDS = frozenset({"op", "type", "subject", "payload", "body"})


@dataclass(frozen=True)
class _ArchitectureUpdate:
    op: str
    record_type: str
    subject: str
    payload: JsonObject
    body: str


@dataclass(frozen=True)
class _RecordState:
    payload: JsonObject
    body: str
    record_id: str | None


@dataclass(frozen=True)
class _PlannedWrite:
    op: str
    update: _ArchitectureUpdate
    record_id: str | None


def _apply(
    project: Project, place: LandingPlace, phase_model: Phase, repo: Path
) -> tuple[str, ...]:
    phase = phase_model.subject
    planned = _plan_architecture_updates(project, phase)
    record = phase_model.record
    git = Git(place.repo)
    actions: list[str] = []
    trees = [*task_worktrees(place, phase), *repair_worktrees(place, phase), place.worktree]
    for tree in trees:
        if tree.is_dir():
            git.remove_worktree(tree)
            actions.append(f"removed worktree {tree}")
    for branch in [
        *git.branches(task_branch(phase, "")),
        *git.branches(repair_branch_prefix(phase)),
    ]:
        git.delete_branch(branch)
        actions.append(f"deleted branch {branch}")
    if git.branch_tip(place.branch) is not None:
        git.delete_branch(place.branch)
        actions.append(f"deleted branch {place.branch}")
    actions.extend(_apply_architecture_writes(project, planned))
    actions.extend(_delete_phase_artifacts(repo, phase))
    steps = _TRANSITIONS.get(record["lifecycle_state"], ())
    for step in steps:
        record = project.update(record["id"], transition=step)
    if steps:
        actions.append(f"closed phase {phase}")
    return tuple(actions)


def _plan_architecture_updates(project: Project, phase: str) -> tuple[_PlannedWrite, ...]:
    planned: list[_PlannedWrite] = []
    simulated: dict[tuple[str, str], _RecordState] = {}
    for update in _architecture_updates(project, phase):
        key = (update.record_type, update.subject)
        state = simulated.get(key)
        if key not in simulated:
            state = _stored_state(project, update.record_type, update.subject)
        if update.op == "create":
            if state is None:
                planned.append(_PlannedWrite("create", update, None))
                simulated[key] = _RecordState(update.payload, update.body, None)
            elif _same_content(state, update):
                simulated[key] = state
            else:
                raise CloseError(
                    f"architecture update cannot create {update.record_type} "
                    f"{update.subject!r}; an active record already has different contents"
                )
            continue
        if state is None:
            raise CloseError(
                f"architecture update cannot supersede {update.record_type} "
                f"{update.subject!r}; no active record"
            )
        if _supersede_changes(state, update):
            planned.append(_PlannedWrite("supersede", update, state.record_id))
            simulated[key] = _RecordState(
                {**state.payload, **update.payload}, update.body, state.record_id
            )
    return tuple(planned)


def _architecture_updates(project: Project, phase: str) -> tuple[_ArchitectureUpdate, ...]:
    blueprint = current_blueprint(project.records(), phase)
    if blueprint is None:
        return ()
    sections = body_sections(blueprint.record.get("body") or "")
    if _ARCHITECTURE_SECTION not in sections:
        return ()
    return _parse_architecture_updates(sections[_ARCHITECTURE_SECTION])


def _parse_architecture_updates(text: str) -> tuple[_ArchitectureUpdate, ...]:
    if text in {"", "none"}:
        return ()
    try:
        parsed: JsonValue = json.loads(text)
    except json.JSONDecodeError as error:
        raise CloseError(f"architecture updates are not valid JSON: {error}") from error
    if not isinstance(parsed, list):
        raise CloseError("architecture updates must be a JSON list")
    return tuple(_architecture_update(index, item) for index, item in enumerate(parsed, start=1))


def _architecture_update(index: int, item: JsonValue) -> _ArchitectureUpdate:
    if not isinstance(item, dict):
        raise CloseError(f"architecture update {index} must be an object")
    if frozenset(item) != _UPDATE_FIELDS:
        raise CloseError(
            f"architecture update {index} must have op, type, subject, payload, and body"
        )
    op = _required_text(item, "op", index)
    record_type = _required_text(item, "type", index)
    subject = _required_text(item, "subject", index)
    if op not in _ARCHITECTURE_OPS:
        raise CloseError(f"architecture update {index} has unknown op {op!r}")
    if record_type not in _ARCHITECTURE_TYPES:
        raise CloseError(f"architecture update {index} has unknown type {record_type!r}")
    payload = item["payload"]
    if not isinstance(payload, dict):
        raise CloseError(f"architecture update {index} payload must be an object")
    body = item["body"]
    if not isinstance(body, str):
        raise CloseError(f"architecture update {index} field 'body' must be a string")
    return _ArchitectureUpdate(op, record_type, subject, payload, body)


def _required_text(item: JsonObject, field: str, index: int) -> str:
    value = item[field]
    if not isinstance(value, str) or not value:
        raise CloseError(f"architecture update {index} field {field!r} must be a non-empty string")
    return value


def _stored_state(project: Project, record_type: str, subject: str) -> _RecordState | None:
    found = project.find(record_type, subject)
    if found is None or found["lifecycle_state"] != "active":
        return None
    return _RecordState(record_payload(found), found.get("body") or "", found["id"])


def _same_content(state: _RecordState, update: _ArchitectureUpdate) -> bool:
    return state.payload == update.payload and _same_body(state.body, update.body)


def _supersede_changes(state: _RecordState, update: _ArchitectureUpdate) -> bool:
    # Supersede merges payload keys, so a later close writes only when that merge would change
    # the active record.
    merged: JsonObject = {**state.payload, **update.payload}
    return merged != state.payload or not _same_body(state.body, update.body)


def _same_body(current: str, proposed: str) -> bool:
    return normalize_body(current) == normalize_body(proposed)


def _apply_architecture_writes(project: Project, planned: tuple[_PlannedWrite, ...]) -> list[str]:
    actions: list[str] = []
    created: dict[tuple[str, str], str] = {}
    for write in planned:
        update = write.update
        key = (update.record_type, update.subject)
        if write.op == "create":
            record = project.create(
                record_type=update.record_type,
                subject=update.subject,
                payload=update.payload,
                body=update.body,
            )
            created[key] = record["id"]
            actions.append(f"created {update.record_type} {update.subject}")
            continue
        record_id = created[key] if write.record_id is None else write.record_id
        project.supersede(record_id, payload=update.payload, body=update.body)
        actions.append(f"superseded {update.record_type} {update.subject}")
    return actions


def _delete_phase_artifacts(repo: Path, phase: str) -> list[str]:
    primary = Git(repo).primary_checkout().resolve()
    target = _phase_artifact_dir(primary, phase)
    if not target.exists():
        return []
    if target.is_symlink() or not target.is_dir():
        raise CloseError(f"{target} is not an artifact directory")
    relative = target.relative_to(primary).as_posix()
    git = Git(primary)
    if _tracked(git, relative):
        if _other_staged_changes(git, relative):
            shutil.rmtree(target)
        else:
            git.text("rm", "-r", "--", relative)
            if target.exists():
                shutil.rmtree(target)
    else:
        shutil.rmtree(target)
    return [f"removed artifacts {relative}"]


def _phase_artifact_dir(primary: Path, phase: str) -> Path:
    phase_path = Path(phase)
    if phase_path.is_absolute() or not phase_path.parts:
        raise CloseError(f"phase {phase!r} does not name a directory under .orchestra/artifacts")
    root = (primary / ".orchestra" / "artifacts").resolve()
    docs = (primary / "docs").resolve()
    cursor = root
    for part in phase_path.parts:
        if part in {"", ".", ".."}:
            raise CloseError(
                f"phase {phase!r} does not name a directory under .orchestra/artifacts"
            )
        cursor = cursor / part
        if cursor.is_symlink():
            raise CloseError(f"refusing to delete symlink {cursor}")
    if not cursor.is_relative_to(primary) or not cursor.is_relative_to(root) or cursor == root:
        raise CloseError(f"phase {phase!r} does not name a directory under .orchestra/artifacts")
    if cursor == docs or docs in cursor.parents or cursor in docs.parents:
        raise CloseError("close does not delete docs/")
    return cursor


def _tracked(git: Git, relative: str) -> bool:
    return bool(git.text("ls-files", "--", relative))


def _other_staged_changes(git: Git, relative: str) -> bool:
    listing = git.text("diff", "--cached", "--name-only")
    prefix = f"{relative}/"
    return any(path != relative and not path.startswith(prefix) for path in listing.splitlines())
