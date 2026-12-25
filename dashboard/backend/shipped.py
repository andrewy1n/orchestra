"""Merged pull requests, newest first, with the phase that each one landed."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from dashboard.backend.progress import requirement_states
from orchestra.views.read.phase import PhaseRow
from orchestra.views.read.pull_requests import PullRequestListing
from orchestra.views.read.snapshot import EffortView

ListingState = Literal["off", "loading", "available", "unavailable"]
ChangeKind = Literal["phase", "feature", "fix", "internal", "other"]

_SUBJECT = re.compile(r"^(?P<type>[a-z]+)(?:\((?P<scope>[^)]+)\))?!?:\s+(?P<text>\S.*)$")
_KINDS: Mapping[str, ChangeKind] = {
    "feat": "feature",
    "fix": "fix",
    "perf": "fix",
    "refactor": "internal",
    "docs": "internal",
    "chore": "internal",
    "test": "internal",
    "build": "internal",
    "ci": "internal",
    "style": "internal",
}
_PHASE_BRANCH = "phase/"


@dataclass(frozen=True, kw_only=True)
class ShippedPhase:
    subject: str
    title: str
    effort: str
    tasks_done: int
    requirements_proven: int
    requirements_total: int


@dataclass(frozen=True, kw_only=True)
class ShippedChange:
    number: int
    url: str
    title: str
    kind: ChangeKind
    scope: str
    merged_at: datetime
    additions: int
    deletions: int
    phase: ShippedPhase | None


@dataclass(frozen=True, kw_only=True)
class ShippedView:
    state: ListingState
    changes: tuple[ShippedChange, ...]


def shipped_view(
    efforts: Sequence[EffortView], pull_requests: PullRequestListing, state: ListingState
) -> ShippedView:
    phases = {phase.subject: (view.effort, phase) for view in efforts for phase in view.phases}
    landed = {
        phase.progress.pull_request.number: phase.subject
        for _, phase in phases.values()
        if phase.progress and phase.progress.pull_request
    }
    changes: list[ShippedChange] = []
    for found in pull_requests:
        if found.merged_at is None:
            continue
        subject = landed.get(found.number) or found.head_branch.removeprefix(_PHASE_BRANCH)
        phase = _shipped_phase(*phases[subject]) if subject in phases else None
        named = _SUBJECT.match(found.title)
        kind = _KINDS.get(named["type"]) if named else None
        changes.append(
            ShippedChange(
                number=found.number,
                url=found.url,
                title=named["text"] if named and kind else found.title,
                kind="phase" if phase else kind or "other",
                scope=(named["scope"] or "") if named and kind else "",
                merged_at=found.merged_at,
                additions=found.additions,
                deletions=found.deletions,
                phase=phase,
            )
        )
    changes.sort(key=lambda change: change.merged_at, reverse=True)
    return ShippedView(state=state, changes=tuple(changes))


def _shipped_phase(effort: str, phase: PhaseRow) -> ShippedPhase:
    states = requirement_states(phase)
    return ShippedPhase(
        subject=phase.subject,
        title=phase.title,
        effort=effort,
        tasks_done=phase.done,
        requirements_proven=sum(met for _, met in states),
        requirements_total=len(states),
    )
