"""`orchestra close`: act on a landed phase only after its pull request merges."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from orchestra.canon import record_payload
from orchestra.canon.errors import RecordShapeError, StoreError
from orchestra.canon.job import refuse_job_write
from orchestra.canon.project import Project
from orchestra.canon.record import normalize_body
from orchestra.canon.sections import body_sections, body_subsections
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.validation import ValidationError
from orchestra.conductor.agents.milestone_runs import DRIVER_LOCK, lock_held
from orchestra.conductor.agents.telemetry import phase_deliver_dir
from orchestra.conductor.landing.landing import (
    LANDING,
    LandingPlace,
    latest_landing,
    latest_pull_request,
    phase_place,
    repair_branch_prefix,
    repair_worktrees,
    task_branch,
    task_worktree,
)
from orchestra.conductor.phases.progress.measures import collect_measures, insert_measures
from orchestra.conductor.phases.progress.repair_settle import settle_merged_phase
from orchestra.score.planning.blueprint import current_blueprint
from orchestra.score.planning.milestone import MilestoneReport, milestone_report
from orchestra.score.planning.phase import Phase, current_phase_model
from orchestra.score.planning.phase_contract import ProvidesMark, parse_deviations, parse_provides
from orchestra.score.planning.repair import Repair, linked_repairs
from orchestra.score.planning.templates import ARCHITECTURE_SECTION
from orchestra.tools import Git, ToolError
from orchestra.tools.errors import OrchestraError


class CloseError(OrchestraError, RuntimeError):
    """The phase cannot be assessed for close; the message names what to fix."""


class PullRequestStates(Protocol):
    def pull_request_state(self, number: int) -> tuple[str, str]: ...


@runtime_checkable
class MergeCommits(Protocol):
    def merge_commit_sha(self, number: int) -> str: ...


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
    milestone: MilestoneReport | None = None
    provides: tuple[ProvidesMark, ...] = ()
    repairs: tuple[str, ...] = ()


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
    records = project.records()
    current = _current_phase(project, phase)
    place = phase_place(current, repo)
    landing = latest_landing(records, phase)
    if landing is not None and not landing.number:
        landing = latest_pull_request(records, phase)
    if landing is None:
        raise CloseError(f"no landing record for phase {phase!r}; run orchestra land first")
    number = landing.number
    url = landing.url
    state, head_sha = states.pull_request_state(number)
    if state != "MERGED":
        message = f"pull request {number} is {state}; close waits for the merge"
        return CloseResult(phase, number, url, state, head_sha, False, (), message)
    provides, outcome_refusals = _outcome_contract(current)
    refusals = (*outcome_refusals, *_refusals(place, phase, head_sha, cwd))
    if refusals:
        message = f"pull request {number} is MERGED; close refused"
        return CloseResult(phase, number, url, state, head_sha, False, refusals, message)
    report = milestone_report(project.records(), current)
    refuse_job_write(project.store_path)
    actions = _apply(project, place, current, repo, head_sha)
    repairs = _settle_repairs(project, repo, current, states, number, head_sha)
    if actions:
        message = f"pull request {number} is MERGED; phase {phase} closed"
    else:
        message = f"pull request {number} is MERGED; phase {phase} has nothing left to do"
    return CloseResult(
        phase, number, url, state, head_sha, True, (), message, actions, report, provides, repairs
    )


def _open_repairs(project: Project, phase: Phase) -> list[Repair]:
    records = project.records()
    return [
        repair for repair in linked_repairs(phase.repairs, records) if repair.resolution is None
    ]


def _settle_repairs(
    project: Project,
    repo: Path,
    phase: Phase,
    states: PullRequestStates,
    number: int,
    merged_head: str,
) -> tuple[str, ...]:
    try:
        if not _open_repairs(project, phase):
            return ()
    except (ValueError, RecordShapeError) as error:
        raise CloseError(str(error)) from error
    if not isinstance(states, MergeCommits):
        raise CloseError("the pull request client cannot read the merge commit for the repairs")
    settled = settle_merged_phase(
        project,
        repo,
        phase.subject,
        merged_head=merged_head,
        merge_commit=states.merge_commit_sha(number),
    )
    return tuple(item.line() for item in settled)


def landed_phases(project: Project) -> tuple[str, ...]:
    seen: dict[str, None] = {}
    for record in project.list(LANDING):
        phase = record_payload(record).get("phase")
        if isinstance(phase, str) and phase:
            seen.setdefault(phase)
    return tuple(seen)


def unclosed_phases(project: Project) -> tuple[str, ...]:
    """Landed phases that are not done, found without reading git."""
    unclosed = {
        record["subject"]
        for record in project.list("score:phase")
        if record["lifecycle_state"] in _TRANSITIONS
    }
    return tuple(phase for phase in landed_phases(project) if phase in unclosed)


def _current_phase(project: Project, phase: str) -> Phase:
    current = current_phase_model(phase, project.records())
    if current is None:
        raise StoreError(f"unknown record: no score:phase with subject {phase!r}")
    return current


def pending_close(project: Project, repo: Path, phase: str) -> bool:
    current = _current_phase(project, phase)
    if current.record["lifecycle_state"] != "done":
        return True
    if any(repair.merge_commit is None for repair in _open_repairs(project, current)):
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
    phases: tuple[str, ...] | None = None,
) -> tuple[CloseResult | str, ...]:
    """Close every landed phase that still has work to close; a failure becomes a message.

    A phase with an active deliver run is left to that run.
    """
    results: list[CloseResult | str] = []
    for phase in landed_phases(project) if phases is None else phases:
        try:
            if lock_held(phase_deliver_dir(repo, phase) / DRIVER_LOCK):
                continue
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


def _outcome_contract(current: Phase) -> tuple[tuple[ProvidesMark, ...], tuple[str, ...]]:
    outcome = body_sections(current.body).get("Outcome")
    sections = body_subsections(outcome or "")
    provides, provides_problems = parse_provides(current.body, sections.get("Provides", ""))
    state = current.record["lifecycle_state"]
    if state == "done":
        return provides, ()
    problems: list[str] = []
    if outcome is None:
        problems.append(f"phase {current.subject} has no ## Outcome")
    elif "Deviations" not in sections:
        problems.append(f"phase {current.subject} has no ### Deviations")
    _, deviation_problems = parse_deviations(sections.get("Deviations", ""))
    problems.extend((*deviation_problems, *provides_problems))
    return provides, tuple(
        f"{problem}. Correct the phase body with "
        f"canon update --type score:phase --id {current.id} "
        f"--expected-revision {current.record['revision']} --body-file <phase-body.md>"
        for problem in problems
    )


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
    project: Project,
    place: LandingPlace,
    phase_model: Phase,
    repo: Path,
    merged_head: str,
) -> tuple[str, ...]:
    phase = phase_model.subject
    planned = _plan_architecture_updates(project, phase)
    record = phase_model.record
    steps = _TRANSITIONS.get(record["lifecycle_state"], ())
    actions: list[str] = []
    measures_body: str | None = None
    if "done" in steps:
        measures = collect_measures(phase_model, project.records(), place.repo, merged_head)
        actions.extend(measures.not_measured_actions())
        measures_body = insert_measures(record.get("body") or phase_model.body, measures.section())
    git = Git(place.repo)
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
    for step in steps:
        if step == "done" and measures_body is not None:
            record = project.update(record["id"], transition=step, body=measures_body)
        else:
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
    if ARCHITECTURE_SECTION not in sections:
        return ()
    return parse_architecture_updates(sections[ARCHITECTURE_SECTION])


def parse_architecture_updates(text: str) -> tuple[_ArchitectureUpdate, ...]:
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
