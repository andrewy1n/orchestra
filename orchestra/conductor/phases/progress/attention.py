"""The Needs you items, and the human gate rows of `orchestra handoff`.

Each Needs you prompt names only a current skill.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

from orchestra.canon.check_run import read_check_run
from orchestra.canon.lifecycle import OPEN_STAGED_STATES
from orchestra.canon.types import Record
from orchestra.conductor.agents.runs import NO_REASON, STOP_LABELS, StoppedRun, resume_prompt
from orchestra.conductor.landing.landing import Landing, latest_pull_request
from orchestra.conductor.model_types import planning_payload as record_payload
from orchestra.conductor.phases.progress.phase_progress import PhasePullRequest, is_draft
from orchestra.conductor.phases.progress.repair_state import descent_covers, repair_stage
from orchestra.score.lookups import (
    current_phases,
    live_work_items,
    prepare_records,
    records_by_id,
)
from orchestra.score.planning.acceptance import read_acceptance
from orchestra.score.planning.blueprint import current_blueprint_record
from orchestra.score.planning.effort import record_effort
from orchestra.score.planning.phase import Phase, read_phase
from orchestra.score.planning.repair import REPAIR_TYPE, read_repair
from orchestra.score.workflow.workflow_blockers import HumanGate, HumanGateKind, human_gates
from orchestra.tools.hash_route import hash_route
from orchestra.tuner.evidence.record_facts import finding_facts

NeedKind = Literal[
    "run-stopped",
    "pr-awaiting-merge",
    "merged-awaiting-close",
    "draft-pr-blockers",
    "blueprint-review",
    "ideas-to-triage",
    "repair-needs-you",
    "repair-sign-off",
]

NEEDS_ORDER: tuple[NeedKind, ...] = (
    "run-stopped",
    "pr-awaiting-merge",
    "merged-awaiting-close",
    "draft-pr-blockers",
    "blueprint-review",
    "ideas-to-triage",
)


@dataclass(frozen=True)
class NeedsYouItem:
    kind: NeedKind
    id: str
    effort: str
    title: str
    text: str
    prompt: str
    href: str
    phase: str = ""
    updated_at: datetime | None = None
    details: tuple[str, ...] | None = None


def _recorded_at(record: Record) -> datetime:
    return datetime.fromisoformat(record["recorded_at"].replace("Z", "+00:00"))


def _phase_item(
    kind: NeedKind,
    phase: Phase,
    title: str,
    text: str,
    prompt: str,
    updated_at: datetime,
    *,
    details: tuple[str, ...] | None = None,
) -> NeedsYouItem:
    return NeedsYouItem(
        kind=kind,
        id=f"{kind}:{phase.subject}",
        effort=phase.effort,
        title=f"{title}: {phase.title or phase.subject}",
        text=text,
        prompt=prompt,
        href=hash_route("phase", phase.effort, phase.subject),
        phase=phase.subject,
        updated_at=updated_at,
        details=details,
    )


def _unread_item(
    phase: Phase, landing: Landing, branch_merged: bool, stamp: datetime
) -> NeedsYouItem:
    number = landing.number
    if branch_merged:
        return _phase_item(
            "merged-awaiting-close",
            phase,
            f"Close after PR #{number}",
            f"The phase branch is merged. The state of PR #{number} is unknown.",
            f"Check that PR #{number} ({landing.url}) is merged. Then run `close {phase.subject}`.",
            stamp,
        )
    return _phase_item(
        "pr-awaiting-merge",
        phase,
        f"Check PR #{number}",
        f"The state of PR #{number} is unknown. It can be open or merged.",
        f"Check PR #{number} ({landing.url}). Merge it if it is open. "
        f"Then run `close {phase.subject}`.",
        stamp,
    )


def _pull_request_item(
    records: Sequence[Record],
    phase: Phase,
    pull_request: PhasePullRequest | None,
    gate_missing: tuple[str, ...] | None,
    branch_merged: bool,
) -> NeedsYouItem | None:
    state = pull_request.state if pull_request else None
    landing = latest_pull_request(records, phase.subject)
    stamp = _recorded_at(landing.record if landing else phase.record)
    if pull_request is not None and state == "open":
        number = pull_request.number
        return _phase_item(
            "pr-awaiting-merge",
            phase,
            f"Merge PR #{number}",
            f"PR #{number} is open and waits for a merge.",
            f"Merge PR #{number} ({pull_request.url}). Then run `close {phase.subject}`.",
            stamp,
        )
    if pull_request is not None and state == "merged":
        number = pull_request.number
        return _phase_item(
            "merged-awaiting-close",
            phase,
            f"Close after PR #{number}",
            f"PR #{number} is merged. The phase is not done.",
            f"Run `close {phase.subject}`. PR #{number} is merged.",
            pull_request.merged_at or stamp,
        )
    if not is_draft(records, phase.subject, state):
        if state not in (None, "unknown") or landing is None:
            return None
        return _unread_item(phase, landing, branch_merged, stamp)
    drafted = pull_request or landing
    if drafted is None:
        return None
    if gate_missing is None:
        text = "The missing gate terms are not available."
        details = (text,)
    else:
        text = "; ".join(gate_missing) or "No gate term is missing."
        details = gate_missing
    checks_passed = gate_missing == ()
    verb = "Update" if checks_passed else "Unblock"
    action = "update" if checks_passed else "clear the blockers on"
    return _phase_item(
        "draft-pr-blockers",
        phase,
        f"{verb} draft PR #{drafted.number}",
        text,
        f"Run `deliver {phase.subject}` to {action} draft PR #{drafted.number} ({drafted.url}).",
        stamp,
        details=details,
    )


def _blueprint_item(records: Sequence[Record], phase: Phase) -> NeedsYouItem | None:
    if phase.record["lifecycle_state"] != "planned":
        return None
    blueprint = current_blueprint_record(records, phase.subject)
    items = live_work_items(phase.subject, records)
    if blueprint is None or any(item["lifecycle_state"] != "planned" for item in items):
        return None
    return _phase_item(
        "blueprint-review",
        phase,
        "Review the blueprint",
        "The blueprint is ready and no work item has started.",
        f"Review the blueprint of phase {phase.subject}. Run `plan {phase.subject}` to change it, "
        f"or `deliver {phase.subject}` to build it.",
        _recorded_at(blueprint),
    )


def _stopped_item(
    phase: Phase,
    stopped: StoppedRun | None,
    pull_request: PhasePullRequest | None,
    draft: NeedsYouItem | None,
) -> NeedsYouItem | None:
    if stopped is None or (pull_request is not None and pull_request.state == "merged"):
        return None
    label = STOP_LABELS.get(stopped.run.cause, stopped.run.cause)
    detail = stopped.run.detail or NO_REASON
    text = detail
    if stopped.in_a_row > 1:
        text = f"{detail.rstrip('.')}. The last {stopped.in_a_row} runs stopped."
    return _phase_item(
        "run-stopped",
        phase,
        label,
        text,
        resume_prompt(stopped.run),
        stopped.run.ended_at or stopped.run.started_at,
        details=(detail, *((draft.details or ()) if draft else ())),
    )


def needs_you_items(
    records: Sequence[Record],
    effort: str,
    *,
    pull_requests: Mapping[str, PhasePullRequest],
    gate_missing: Mapping[str, tuple[str, ...]],
    branch_merged: Collection[str],
    stopped_runs: Mapping[str, StoppedRun],
) -> list[NeedsYouItem]:
    """Return the items of one effort. A phase with no PR state falls back to its landing.

    The item of a stopped run replaces the draft item of the same phase and keeps its gate terms.
    """
    with prepare_records(records):
        phases = current_phases(records)
        owned = sorted(
            (
                read_phase(record)
                for record in phases.values()
                if record["lifecycle_state"] in OPEN_STAGED_STATES
                and record_effort(record) == effort
            ),
            key=lambda phase: (phase.ordinal, phase.subject),
        )
        found: list[NeedsYouItem | None] = []
        for phase in owned:
            pull_request = pull_requests.get(phase.subject)
            landed = _pull_request_item(
                records,
                phase,
                pull_request,
                gate_missing.get(phase.subject),
                phase.subject in branch_merged,
            )
            draft = landed if landed and landed.kind == "draft-pr-blockers" else None
            stopped = _stopped_item(phase, stopped_runs.get(phase.subject), pull_request, draft)
            found.append(stopped)
            if stopped is None or draft is None:
                found.append(landed)
            if stopped is None:
                found.append(_blueprint_item(records, phase))
    return sorted(
        (item for item in found if item is not None),
        key=lambda item: NEEDS_ORDER.index(item.kind),
    )


def repair_needs_items(records: Sequence[Record], repo: Path) -> list[NeedsYouItem]:
    items: list[NeedsYouItem] = []
    covers_for = descent_covers(repo)
    with prepare_records(records):
        phases = current_phases(records)
        for record in records:
            if record["record_type"] != REPAIR_TYPE or record["lifecycle_state"] != "active":
                continue
            repair = read_repair(record)
            stage = repair_stage(repair, records, covers_for=covers_for)
            if stage.stage != "needs-you":
                continue
            phase = phases.get(stage.phase or "")
            effort = record_effort(phase) if phase is not None else repair.effort
            kind: NeedKind = (
                "repair-sign-off"
                if phase is not None
                and phase["lifecycle_state"] == "in_progress"
                and repair.proof != "regression"
                and (repair.exception is None or repair.exception_approved_by is not None)
                else "repair-needs-you"
            )
            items.append(
                NeedsYouItem(
                    kind=kind,
                    id=f"{kind}:{repair.subject}",
                    effort=effort or "",
                    phase=stage.phase or "",
                    title=repair.title,
                    text=stage.reason,
                    prompt=f"Review repair {repair.subject}. {stage.reason}",
                    href=hash_route("repairs", repair.subject),
                    updated_at=_recorded_at(record),
                    details=(stage.reason, stage.proof_failure) if stage.proof_failure else None,
                )
            )
    return items


def ideas_needs_items(untriaged: Sequence[Record]) -> list[NeedsYouItem]:
    """Return the one project item for the open ideas with no area or no kind."""
    if not untriaged:
        return []
    count = len(untriaged)
    noun, verb = ("idea", "has") if count == 1 else ("ideas", "have")
    return [
        NeedsYouItem(
            kind="ideas-to-triage",
            id="ideas-to-triage",
            effort="",
            title=f"Triage {count} {noun}",
            text=f"{count} open {noun} {verb} no area or no kind.",
            prompt="Run `triage-ideas`.",
            href=hash_route("ideas"),
            updated_at=max(_recorded_at(record) for record in untriaged),
        )
    ]


@dataclass(frozen=True)
class GateRow:
    kind: HumanGateKind
    record_id: str
    subject: str
    text: str


def gate_rows(
    records: list[Record], effort: str, *, gates: Sequence[HumanGate] | None = None
) -> list[GateRow]:
    by_id = records_by_id(records)
    rows: list[GateRow] = []
    for gate in human_gates(records) if gates is None else gates:
        record = gate.record
        payload = record_payload(record)
        question = gate.kind in ("blocking-question", "open-question")
        if (record["subject"] if question else record_effort(record) or "") != effort:
            continue
        if gate.kind == "unsigned-check":
            run = read_check_run(record)
            acceptance = by_id.get(run.criterion_id)
            if acceptance is not None and acceptance["record_type"] != "score:acceptance":
                acceptance = None
            subject = acceptance["subject"] if acceptance else record["subject"]
            criterion = (read_acceptance(acceptance).criteria or "") if acceptance else ""
            text = f"{criterion} {run.result}".strip()
        elif gate.kind == "needs-human":
            subject, text = record["subject"], finding_facts(record).claim
        else:
            subject, text = record["subject"], payload.get("scope", "")
        rows.append(GateRow(gate.kind, record["id"], subject, text))
    return rows
