"""The Needs you items, and the human gate rows of `orchestra handoff`.

Each Needs you prompt names only a current skill.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from orchestra.canon.check_run import read_check_run
from orchestra.canon.payload_view import payload_field_equals
from orchestra.canon.types import Record
from orchestra.conductor.landing.landing import Landing, latest_pull_request
from orchestra.conductor.model_types import planning_payload as record_payload
from orchestra.conductor.phases.progress.phase_progress import PhasePullRequest, is_draft
from orchestra.score.facts.workspace_facts import MILESTONE_TYPE
from orchestra.score.lookups import (
    current_phases,
    current_version,
    latest_record,
    live_work_items,
    prepare_records,
    records_by_id,
    records_of_type,
)
from orchestra.score.planning.acceptance import read_acceptance
from orchestra.score.planning.blueprint import current_blueprint_record
from orchestra.score.planning.effort import record_effort
from orchestra.score.planning.milestone import exit_criteria, milestone_facts, phase_outcome
from orchestra.score.planning.phase import Phase, read_phase
from orchestra.score.workflow.workflow_blockers import HumanGate, HumanGateKind, human_gates
from orchestra.tools.hash_route import hash_route
from orchestra.tuner.evidence.record_facts import finding_facts

NeedKind = Literal[
    "pr-awaiting-merge",
    "merged-awaiting-close",
    "draft-pr-blockers",
    "blueprint-review",
    "ideas-to-triage",
    "milestone-unmet",
]

NEEDS_ORDER: tuple[NeedKind, ...] = (
    "pr-awaiting-merge",
    "merged-awaiting-close",
    "draft-pr-blockers",
    "blueprint-review",
    "ideas-to-triage",
    "milestone-unmet",
)
_OPEN_PHASE_STATES = ("planned", "in_progress")
_CLOSED_MILESTONE_STATES = ("done", "withdrawn")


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


def _milestone_item(
    records: Sequence[Record], effort: str, subject: str, phases: Mapping[str, Record]
) -> NeedsYouItem | None:
    milestone = current_version(MILESTONE_TYPE, subject, records)
    if milestone is None or milestone["lifecycle_state"] in _CLOSED_MILESTONE_STATES:
        return None
    members = [
        record
        for record in phases.values()
        if payload_field_equals(record, "milestone", subject)
        and record["lifecycle_state"] != "withdrawn"
    ]
    bodies = [record.get("body") or "" for record in members]
    if any(record["lifecycle_state"] != "done" for record in members) or not any(
        phase_outcome(body) for body in bodies
    ):
        return None
    unmet = [
        criterion.text
        for criterion in exit_criteria(milestone.get("body") or "", bodies)
        if not criterion.met
    ]
    if not unmet:
        return None
    latest = latest_record([milestone, *members])
    return NeedsYouItem(
        kind="milestone-unmet",
        id=f"milestone-unmet:{subject}",
        effort=effort,
        title=f"Unmet exit criteria: {milestone_facts(milestone).title}",
        text="; ".join(unmet),
        prompt=f"Run `align` to plan the unmet exit criteria of milestone {subject} "
        f"(effort {effort}).",
        href=hash_route("milestone", effort, subject),
        updated_at=_recorded_at(latest or milestone),
    )


def needs_you_items(
    records: Sequence[Record],
    effort: str,
    *,
    pull_requests: Mapping[str, PhasePullRequest],
    gate_missing: Mapping[str, tuple[str, ...]],
    branch_merged: Collection[str],
) -> list[NeedsYouItem]:
    """Return the items of one effort. A phase with no PR state falls back to its landing."""
    with prepare_records(records):
        phases = current_phases(records)
        owned = sorted(
            (
                read_phase(record)
                for record in phases.values()
                if record["lifecycle_state"] in _OPEN_PHASE_STATES
                and record_effort(record) == effort
            ),
            key=lambda phase: (phase.ordinal, phase.subject),
        )
        found = [
            item
            for phase in owned
            for item in (
                _pull_request_item(
                    records,
                    phase,
                    pull_requests.get(phase.subject),
                    gate_missing.get(phase.subject),
                    phase.subject in branch_merged,
                ),
                _blueprint_item(records, phase),
            )
        ]
        found.extend(
            _milestone_item(records, effort, subject, phases)
            for subject in sorted(
                {
                    record["subject"]
                    for record in records_of_type(records, MILESTONE_TYPE)
                    if record_effort(record) == effort
                }
            )
        )
    return sorted(
        (item for item in found if item is not None),
        key=lambda item: NEEDS_ORDER.index(item.kind),
    )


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
