from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from orchestra.canon import record_payload
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.fields import optional_text, optional_text_list, required_int, required_text
from orchestra.canon.lifecycle import is_inactive
from orchestra.canon.types import JsonObject, Record
from orchestra.score.lookups import current_phase, current_phases


@dataclass(frozen=True)
class Phase:
    id: str
    subject: str
    title: str
    ordinal: int
    effort: str
    milestone: str | None
    weight: Literal["light", "full"] | None
    oracle_policy: Literal["none", "frozen"] | None
    body: str
    record: Record
    repairs: tuple[str, ...] = ()


def _weight(record: Record, payload: JsonObject) -> Literal["light", "full"] | None:
    value = optional_text(record, payload, "weight")
    if value is None or value == "light" or value == "full":
        return value
    raise RecordShapeError(record["id"], "weight", "must be light or full")


def _oracle_policy(record: Record, payload: JsonObject) -> Literal["none", "frozen"] | None:
    value = optional_text(record, payload, "oracle_policy")
    if value is None or value == "none" or value == "frozen":
        return value
    raise RecordShapeError(record["id"], "oracle_policy", "must be none or frozen")


def _body(record: Record) -> str:
    body: object = record.get("body", "")
    if not isinstance(body, str):
        raise RecordShapeError(record["id"], "body", "must be a string")
    return body


def phase_title(record: Record) -> str:
    title = record_payload(record).get("title")
    return title if isinstance(title, str) and title else record["subject"]


def read_phase(record: Record) -> Phase:
    payload = record_payload(record)
    return Phase(
        id=record["id"],
        subject=record["subject"],
        title=required_text(record, payload, "title"),
        ordinal=required_int(record, payload, "ordinal"),
        effort=required_text(record, payload, "effort"),
        milestone=optional_text(record, payload, "milestone"),
        weight=_weight(record, payload),
        oracle_policy=_oracle_policy(record, payload),
        body=_body(record),
        record=record,
        repairs=optional_text_list(record, payload, "repairs"),
    )


def current_phase_model(slug: str, records: Sequence[Record]) -> Phase | None:
    record = current_phase(slug, records)
    return read_phase(record) if record is not None else None


def structured_phases(specs: Sequence[Record], phases: Sequence[Record]) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    for record in specs:
        if is_inactive(record["lifecycle_state"]):
            continue
        payload = record_payload(record)
        effort, phase = payload.get("effort"), payload.get("phase")
        if isinstance(effort, str) and effort and isinstance(phase, str) and phase:
            found.add((effort, phase))
    for current in current_phases(phases).values():
        model = read_phase(current)
        if model.weight == "light":
            found.add((model.effort, model.subject))
    return found


DEFAULT_LANDING_BASE = "main"
_LANDING_HEADING = re.compile(r"^##\s+Landing\s*$")
_NEXT_HEADING = re.compile(r"^##\s+")
_LANDING_LINE = re.compile(
    r"^(?:[-*]\s+)?(repo|worktree|branch|base)\s*:\s*(.+?)\s*$", re.IGNORECASE
)


@dataclass(frozen=True)
class LandingSpec:
    present: bool = False
    repo: str = ""
    worktree: str = ""
    branch: str = ""
    base: str = ""


def _unwrap_landing_value(value: str) -> str:
    text = value.strip()
    if len(text) >= 2 and text.startswith("`") and text.endswith("`"):
        text = text[1:-1].strip()
    return text


def parse_landing(body: str) -> LandingSpec:
    """Read `Repo:`, `Worktree:`, `Branch:` and `Base:` lines from the `## Landing` section."""
    inside = False
    found = False
    values: dict[str, str] = {}
    for line in body.splitlines():
        if _LANDING_HEADING.match(line):
            inside = True
            found = True
            continue
        if inside and _NEXT_HEADING.match(line):
            break
        if not inside:
            continue
        match = _LANDING_LINE.match(line.strip())
        if match:
            values.setdefault(match.group(1).lower(), _unwrap_landing_value(match.group(2)))
    return LandingSpec(
        present=found,
        repo=values.get("repo", ""),
        worktree=values.get("worktree", ""),
        branch=values.get("branch", ""),
        base=values.get("base", ""),
    )


def landing_base_ref(phase: Phase | None) -> str:
    """Return the Landing base ref for a phase, defaulting to `DEFAULT_LANDING_BASE`."""
    if phase is None:
        return DEFAULT_LANDING_BASE
    return parse_landing(phase.body).base or DEFAULT_LANDING_BASE
