"""Read `conductor:landing` records written by `orchestra land`."""

from __future__ import annotations

import fcntl
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal, Protocol

from orchestra.canon import record_payload
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.fields import optional_text, required_int, required_text
from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.verification.evidence.revision import revision_matches
from orchestra.score.lookups import corrected_ids, latest_record, records_by_field
from orchestra.score.planning.phase import (
    DEFAULT_LANDING_BASE,
    LandingSpec,
    Phase,
    parse_landing,
    read_phase,
)
from orchestra.tools import Git
from orchestra.tools.errors import OrchestraError

LANDING = "conductor:landing"
PROOF_PACKET = "conductor:proof-packet"

LandingProofState = Literal["landed", "no-landing", "failed", "no-packet", "not-at-head"]
LandingOutcome = Literal["success", "fail", "blocked", "skipped", "pending"]
PUBLISHED_RESULTS: tuple[LandingOutcome, ...] = ("success", "pending")


@dataclass(frozen=True)
class Landing:
    id: str
    phase: str
    effort: str | None
    number: int
    url: str
    head_sha: str | None
    result: LandingOutcome
    recorded_at: str
    record: Record

    @property
    def published(self) -> bool:
        """A Ready pull request holds this head; `pending` means nothing waited for its CI."""
        return self.result in PUBLISHED_RESULTS


@dataclass(frozen=True)
class ProofPacket:
    id: str
    phase: str
    effort: str | None
    revision: str
    base: str | None
    kind: str
    recorded_at: str
    record: Record


def _result(record: Record, payload: JsonObject) -> LandingOutcome:
    value = required_text(record, payload, "result")
    if (
        value == "success"
        or value == "fail"
        or value == "blocked"
        or value == "skipped"
        or value == "pending"
    ):
        return value
    raise RecordShapeError(
        record["id"], "result", "must be success, fail, blocked, skipped or pending"
    )


def read_landing(record: Record) -> Landing:
    payload = record_payload(record)
    result = _result(record, payload)
    recorded = result in PUBLISHED_RESULTS or "head_sha" in payload
    head = required_text(record, payload, "head_sha") if recorded else None
    return Landing(
        id=record["id"],
        phase=required_text(record, payload, "phase"),
        effort=optional_text(record, payload, "effort"),
        number=required_int(record, payload, "number"),
        url=required_text(record, payload, "url"),
        head_sha=head if result in PUBLISHED_RESULTS else head or None,
        result=result,
        recorded_at=record.get("recorded_at", ""),
        record=record,
    )


def read_proof_packet(record: Record) -> ProofPacket:
    payload = record_payload(record)
    return ProofPacket(
        id=record["id"],
        phase=required_text(record, payload, "phase"),
        effort=optional_text(record, payload, "effort"),
        revision=required_text(record, payload, "revision"),
        base=optional_text(record, payload, "base"),
        kind=required_text(record, payload, "kind"),
        recorded_at=record.get("recorded_at", ""),
        record=record,
    )


def _landing_records(records: Sequence[Record], phase: str) -> list[Record]:
    return list(records_by_field(records, LANDING, "phase", phase))


def latest_landing(records: Sequence[Record], phase: str) -> Landing | None:
    """Return the newest landing for a phase, or None."""
    record = latest_record(_landing_records(records, phase))
    return read_landing(record) if record is not None else None


def has_published_landing(records: Sequence[Record], phase: str) -> bool:
    return any(read_landing(record).published for record in _landing_records(records, phase))


def landed_head(records: Sequence[Record], phase: str) -> str | None:
    """Return the head of the newest published landing of a phase, or None."""
    record = latest_record(
        record for record in _landing_records(records, phase) if read_landing(record).published
    )
    return read_landing(record).head_sha if record is not None else None


def latest_pull_request(records: Sequence[Record], phase: str) -> Landing | None:
    """Return the newest landing of a phase that opened a pull request, or None."""
    opened = [
        landing.record
        for landing in map(read_landing, _landing_records(records, phase))
        if landing.number
    ]
    record = latest_record(opened)
    return read_landing(record) if record is not None else None


def landing_payload(
    phase: str, number: int, url: str, head_sha: str, result: str, effort: str | None
) -> JsonObject:
    payload: JsonObject = {
        "phase": phase,
        "number": number,
        "url": url,
        "head_sha": head_sha,
        "result": result,
    }
    if effort:
        payload["effort"] = effort
    return payload


_SECTIONS = (
    ("problem", "Problem"),
    ("approach", "Approach"),
    ("exit_criteria", "Exit criteria"),
)


def describe_phase(phase: Record) -> dict[str, str]:
    """Read the Problem, Approach and Exit criteria sections of a phase body."""
    sections = body_sections(phase.get("body") or "")
    found = {key: sections.get(heading, "") for key, heading in _SECTIONS}
    return {key: text for key, text in found.items() if text}


def pull_request_title(phase: Record) -> str:
    title = record_payload(phase).get("title")
    name = title if isinstance(title, str) and title else phase["subject"]
    return f"{name} ({phase['subject']})"


def _demote(markdown: str) -> str:
    return re.sub(r"^(#{2,5}) ", r"#\1 ", markdown, flags=re.MULTILINE)


def _without_diff(markdown: str) -> str:
    return re.sub(r"(?ms)^## Diff\s*$.*?(?=^## |\Z)", "", markdown).strip()


def _raw_sections(body: str) -> dict[str, str]:
    headings = list(re.finditer(r"^## (.+?)[ \t]*$", body, flags=re.MULTILINE))
    sections: dict[str, str] = {}
    for position, heading in enumerate(headings):
        end = headings[position + 1].start() if position + 1 < len(headings) else len(body)
        sections.setdefault(heading.group(1), body[heading.end() : end])
    return sections


class ChangeArea(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def summary(self) -> str: ...

    @property
    def files(self) -> Sequence[str]: ...


_PACKET_SHAPE = ("Summary", "Verified (Block)", "Surface (Human Eyes)", "Advisory")


def _clean_proof_section(text: str) -> bool:
    stripped = text.strip()
    return not stripped or stripped == "None." or stripped.startswith("None —")


def _what_changed(change_map: Sequence[ChangeArea]) -> str:
    lines = ["## What changed"]
    for area in change_map:
        lines.extend(("", f"### {area.name}", "", area.summary, ""))
        lines.extend(f"- `{path}`" for path in area.files)
    return "\n".join(lines)


def _gate_receipt(verified: str, advisory: str) -> str:
    blocks = [f"### Verified (Block){verified.rstrip()}"]
    if not _clean_proof_section(advisory):
        blocks.append(f"### Advisory{advisory.rstrip()}")
    inner = "\n\n".join(blocks)
    return f"<details><summary>Gate receipt...</summary>\n\n{inner}\n\n</details>"


def _format_packet(packet: str) -> tuple[str, str]:
    stripped = _without_diff(packet.strip())
    sections = _raw_sections(stripped)
    comments = sections.get("External comments", "").strip()
    external = f"## External comments\n\n{comments}" if comments else ""
    if not all(name in sections for name in _PACKET_SHAPE):
        body = stripped
        if comments:
            body = re.sub(r"(?ms)^## External comments\s*$.*?(?=^## |\Z)", "", body).strip()
        return _demote(body), external
    parts: list[str] = []
    summary = sections.get("Summary", "")
    if summary.strip():
        parts.append(f"### Summary{summary.rstrip()}")
    surface = sections.get("Surface (Human Eyes)", "")
    if not _clean_proof_section(surface):
        parts.append(f"### Surface (Human Eyes){surface.rstrip()}")
    parts.append(_gate_receipt(sections.get("Verified (Block)", ""), sections.get("Advisory", "")))
    return "\n\n".join(parts), external


def pull_request_body(
    description: Mapping[str, str],
    packet: str,
    *,
    contract_deviations: Sequence[str] = (),
    stabilize_log: str = "",
    blocker_section: str = "",
    visual_section: str = "",
    change_map: Sequence[ChangeArea] = (),
) -> str:
    """Say what the pull request is for, surface deviations/blockers, and include proof."""
    parts: list[str] = []
    if contract_deviations:
        deviation_lines = "\n".join(f"- {item}" for item in contract_deviations)
        parts.append(f"## Contract Deviations\n\n{deviation_lines}")
    if description.get("problem"):
        parts.append(f"## What this PR is for\n\n{description['problem']}")
    if description.get("approach"):
        parts.append(f"## Approach\n\n{description['approach']}")
    if description.get("exit_criteria"):
        parts.append(f"## Exit criteria\n\n{description['exit_criteria']}")
    if change_map:
        parts.append(_what_changed(change_map))
    if blocker_section.strip():
        parts.append(f"## Blockers & Options\n\n{blocker_section.strip()}")
    external = ""
    if packet.strip():
        formatted, external = _format_packet(packet)
        parts.append(f"## Proof packet\n\n{formatted}")
    if external:
        parts.append(external)
    if visual_section.strip():
        parts.append(visual_section.strip())
    if stabilize_log.strip():
        parts.append(f"## Stabilize Log\n\n{stabilize_log.strip()}")
    return "\n\n".join(parts) + ("\n" if parts else "")


@dataclass(frozen=True)
class LandingPlace:
    repo: Path
    worktree: Path
    branch: str
    base: str


MILESTONE_PREFIX = "milestone/"


def is_milestone_branch(name: str) -> bool:
    return name.startswith(MILESTONE_PREFIX)


def kept_milestone_ref(branch: str) -> str:
    """A ref that keeps the last seen milestone tip after the branch is deleted."""
    return f"refs/orchestra/{branch}"


def keep_milestone_tip(git: Git, branch: str, tip: str) -> None:
    ref = kept_milestone_ref(branch)
    kept = git.resolve(ref)
    if kept is None or (kept != tip and git.is_ancestor(kept, tip)):
        git.text("update-ref", ref, tip)


def update_milestone_branch(repo: Path, branch: str) -> str | None:
    """Fast-forward the local milestone branch from `origin`, creating it when missing.

    Any other branch name is left alone. Git refuses a branch that diverged, is
    checked out, or is missing on `origin`. Return that refusal, never force.
    """
    if not is_milestone_branch(branch):
        return None
    git = Git(repo)
    with (git.common_dir() / "orchestra-milestone.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = git.run("fetch", "--no-tags", "origin", f"refs/heads/{branch}:refs/heads/{branch}")
        if result.returncode == 0:
            if (tip := git.branch_tip(branch)) is not None:
                keep_milestone_tip(git, branch, tip)
            return None
    detail = result.stderr.strip() or result.stdout.strip()
    return f"cannot update local branch {branch} from origin: {detail}"


def landing_base(project: Project, slug: str) -> str:
    phase = project.find("score:phase", slug)
    if phase is None:
        raise ValueError(f"phase {slug!r} not found; cannot resolve its Landing base")
    return phase_place(read_phase(phase), project.project_root).base


def _resolve_path(store: Path, value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else store / path


def landing_repo(store: Path, landing: LandingSpec) -> Path:
    if not landing.repo:
        return store
    return _resolve_path(store, landing.repo)


def landing_worktree(store: Path, phase_slug: str, landing: LandingSpec) -> Path:
    if landing.worktree:
        return _resolve_path(store, landing.worktree)
    return landing_repo(store, landing) / ".worktrees" / phase_slug


def _place(slug: str, spec: LandingSpec, store: Path) -> LandingPlace:
    return LandingPlace(
        repo=landing_repo(store, spec),
        worktree=landing_worktree(store, slug, spec),
        branch=spec.branch or f"phase/{slug}",
        base=spec.base or DEFAULT_LANDING_BASE,
    )


class LandingPlaceError(OrchestraError, ValueError):
    """The phase body has no ## Landing section."""

    def __init__(self, phase: str) -> None:
        super().__init__(f"phase {phase!r} has no ## Landing section")
        self.phase = phase


def phase_place(phase: Phase, store: Path, *, base: str | None = None) -> LandingPlace:
    """Return where a phase lands, allowing an explicit base for standalone landing."""
    spec = parse_landing(phase.body)
    if not spec.present and base is None:
        raise LandingPlaceError(phase.subject)
    place = _place(phase.subject, spec, store)
    return replace(place, base=base) if base is not None else place


def task_worktree(place: LandingPlace, phase: str, task: str) -> Path:
    return place.repo / ".worktrees" / f"{phase}--{task}"


def task_branch(phase: str, task: str) -> str:
    return f"task/{phase}/{task}"


def repair_branch(phase: str, round_number: int, lane: str) -> str:
    return f"repair/{phase}/r{round_number}/{lane}"


def repair_branch_prefix(phase: str) -> str:
    return f"repair/{phase}/"


def repair_worktree(place: LandingPlace, phase: str, round_number: int, lane: str) -> Path:
    return place.repo / ".worktrees" / f"{phase}--r{round_number}-{lane}"


def repair_worktrees(place: LandingPlace, phase: str) -> tuple[Path, ...]:
    parent = place.repo / ".worktrees"
    if not parent.is_dir():
        return ()
    prefix = f"{phase}--r"
    return tuple(
        sorted(path for path in parent.iterdir() if path.is_dir() and path.name.startswith(prefix))
    )


def _effort(record: Record) -> str | None:
    value = record_payload(record).get("effort")
    return value if isinstance(value, str) and value else None


def _belongs(packet: Record, slug: str, effort: str | None, corrected: set[str]) -> bool:
    if packet["id"] in corrected or record_payload(packet).get("phase") != slug:
        return False
    packet_effort = _effort(packet)
    return packet_effort is None or packet_effort == effort


def belongs_to_phase(records: Sequence[Record], phase: Record, packet: Record) -> bool:
    return _belongs(packet, phase["subject"], _effort(phase), corrected_ids(records))


def _latest_packet_record(
    records: Sequence[Record], slug: str, effort: str | None, head: str | None
) -> Record | None:
    corrected = corrected_ids(records)
    return latest_record(
        [
            record
            for record in records_by_field(records, PROOF_PACKET, "phase", slug)
            if _belongs(record, slug, effort, corrected)
            and (
                head is None or revision_matches(str(record_payload(record).get("revision")), head)
            )
        ]
    )


def proof_packet(
    records: Sequence[Record], phase: Phase, head: str | None = None
) -> ProofPacket | None:
    """Return the latest belonging proof packet, at `head` when one is given."""
    record = _latest_packet_record(records, phase.subject, phase.effort, head)
    return read_proof_packet(record) if record is not None else None


class LandingProofError(OrchestraError, ValueError):
    def __init__(self, record_id: str, field: str) -> None:
        super().__init__(f"{record_id}: payload field {field!r} is missing or not a string")
        self.record_id = record_id
        self.field = field


def landing_proof_state(records: Sequence[Record], phase: Phase) -> LandingProofState:
    """Decide where a phase's latest landing stands against its latest proof packet."""
    landing = latest_landing(records, phase.subject)
    if landing is None:
        return "no-landing"
    if not landing.published:
        return "failed"
    try:
        packet = proof_packet(records, phase)
    except RecordShapeError as error:
        if error.field != "revision":
            raise
        raise LandingProofError(error.record_id, error.field) from error
    if packet is None:
        return "no-packet"
    return "landed" if revision_matches(landing.head_sha or "", packet.revision) else "not-at-head"
