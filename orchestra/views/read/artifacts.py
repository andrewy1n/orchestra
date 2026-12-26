"""The artifact library read model: library, history, revision content and compare."""

from __future__ import annotations

import difflib
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from orchestra.canon.errors import StoreError
from orchestra.canon.payload_view import payload_field
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.score.lookups import latest_record
from orchestra.score.planning.artifact_records import ARTIFACT_TYPE, FORMATS
from orchestra.score.planning.blueprint import BLUEPRINT_TYPE, read_blueprint
from orchestra.tools.errors import OrchestraError
from orchestra.views.read.store import catalog_records

RASTER_FORMATS = frozenset({"png", "jpeg", "webp"})
CONTEXT_LINES = 3
LineKind = Literal["context", "add", "remove"]
CompareMode = Literal["text", "visual"]


class ArtifactReadError(OrchestraError):
    """A failed artifact read. The message names the record."""


class ArtifactNotFound(ArtifactReadError):
    pass


class SubjectMismatch(ArtifactReadError):
    pass


class CorruptArtifact(ArtifactReadError):
    pass


class UnsupportedFormat(CorruptArtifact):
    pass


class DanglingPin(CorruptArtifact):
    pass


@dataclass(frozen=True)
class PinningBlueprint:
    phase: str
    effort: str
    revisions: tuple[str, ...]


@dataclass(frozen=True)
class RevisionSummary:
    id: str
    title: str
    format: str
    digest: str
    byte_count: int
    recorded_at: str


@dataclass(frozen=True)
class LibraryEntry:
    subject: str
    latest: RevisionSummary
    revision_count: int
    ideas: tuple[str, ...]
    efforts: tuple[str, ...]
    phases: tuple[str, ...]
    pinned_by: tuple[PinningBlueprint, ...]


@dataclass(frozen=True)
class HistoryRevision:
    ordinal: int
    summary: RevisionSummary
    ideas: tuple[str, ...]
    efforts: tuple[str, ...]
    phases: tuple[str, ...]
    latest: bool
    content_changed: bool
    pinned_by: tuple[PinningBlueprint, ...]


@dataclass(frozen=True)
class RevisionContent:
    id: str
    subject: str
    format: str
    data: bytes


@dataclass(frozen=True)
class DiffLine:
    kind: LineKind
    text: str


@dataclass(frozen=True)
class Hunk:
    base_start: int
    base_count: int
    head_start: int
    head_count: int
    lines: tuple[DiffLine, ...]


@dataclass(frozen=True)
class Comparison:
    subject: str
    base: RevisionSummary
    head: RevisionSummary
    mode: CompareMode
    identical: bool
    added: int
    removed: int
    hunks: tuple[Hunk, ...]


def _summary(record: Record) -> RevisionSummary:
    record_id = record["id"]
    format_name = payload_field(record, "format")
    if not isinstance(format_name, str) or format_name not in FORMATS:
        raise UnsupportedFormat(
            f"artifact revision {record_id} has unsupported format {format_name!r}"
        )
    digest = payload_field(record, "digest")
    if not isinstance(digest, str) or not digest:
        raise CorruptArtifact(f"artifact revision {record_id} has no content digest")
    byte_count = payload_field(record, "byte_count")
    if not isinstance(byte_count, int) or isinstance(byte_count, bool) or byte_count < 0:
        raise CorruptArtifact(f"artifact revision {record_id} has no byte count")
    title = payload_field(record, "title")
    if not isinstance(title, str):
        raise CorruptArtifact(f"artifact revision {record_id} has no title")
    return RevisionSummary(record_id, title, format_name, digest, byte_count, record["recorded_at"])


def _links(revisions: Sequence[Record], key: str) -> tuple[str, ...]:
    values = (payload_field(record, key) for record in revisions)
    return tuple(sorted({value for value in values if isinstance(value, str) and value}))


def _chains(records: Sequence[Record]) -> dict[str, tuple[Record, ...]]:
    """Revisions of each subject in publish order, first publish first."""
    by_subject: dict[str, list[Record]] = defaultdict(list)
    for record in records:
        if record["record_type"] == ARTIFACT_TYPE:
            by_subject[record["subject"]].append(record)
    chains: dict[str, tuple[Record, ...]] = {}
    for subject, group in by_subject.items():
        ids = {record["id"] for record in group}
        successors: dict[str, Record] = {}
        roots: list[Record] = []
        for record in group:
            predecessors = [p for p in record["relationships"].get("supersedes", []) if p in ids]
            if not predecessors:
                roots.append(record)
            elif predecessors[0] in successors:
                raise CorruptArtifact(
                    f"artifact revision {record['id']} forks the history of {subject!r}"
                )
            else:
                successors[predecessors[0]] = record
        ordered = roots[:1]
        while ordered and ordered[-1]["id"] in successors:
            ordered.append(successors[ordered[-1]["id"]])
        if len(roots) != 1 or len(ordered) != len(group):
            raise CorruptArtifact(
                f"artifact subject {subject!r} has a broken revision chain: "
                + ", ".join(sorted(ids))
            )
        chains[subject] = tuple(ordered)
    return chains


def latest_revisions(records: Sequence[Record]) -> dict[str, tuple[str, int]]:
    """The latest revision id and ordinal of each artifact subject."""
    return {subject: (chain[-1]["id"], len(chain)) for subject, chain in _chains(records).items()}


def _usage(
    records: Sequence[Record], chains: dict[str, tuple[Record, ...]]
) -> dict[str, list[PinningBlueprint]]:
    """The active blueprints that pin each subject, with the pinned revision ids."""
    subjects = {r["id"]: subject for subject, chain in chains.items() for r in chain}
    active = [
        record
        for record in records
        if record["record_type"] == BLUEPRINT_TYPE and record["lifecycle_state"] == "active"
    ]
    phases = sorted({p for r in active if isinstance(p := payload_field(r, "phase"), str)})
    usage: dict[str, list[PinningBlueprint]] = defaultdict(list)
    for phase in phases:
        record = latest_record(r for r in active if payload_field(r, "phase") == phase)
        if record is None:
            continue
        blueprint = read_blueprint(record)
        pinned: dict[str, list[str]] = defaultdict(list)
        for pin in blueprint.artifact_pins:
            subject = subjects.get(pin)
            if subject is None:
                raise DanglingPin(
                    f"blueprint {record['id']} for {blueprint.phase} pins {pin}, "
                    "which is not an artifact revision"
                )
            pinned[subject].append(pin)
        for subject, pins in pinned.items():
            usage[subject].append(PinningBlueprint(blueprint.phase, blueprint.effort, tuple(pins)))
    return usage


def library(project: Project) -> tuple[LibraryEntry, ...]:
    """Every artifact subject with its latest revision, links and active pins."""
    records = catalog_records(project)
    chains = _chains(records)
    usage = _usage(records, chains)
    entries: list[LibraryEntry] = []
    for subject, chain in chains.items():
        entries.append(
            LibraryEntry(
                subject=subject,
                latest=_summary(chain[-1]),
                revision_count=len(chain),
                ideas=_links(chain, "idea"),
                efforts=_links(chain, "effort"),
                phases=_links(chain, "phase"),
                pinned_by=tuple(usage.get(subject, ())),
            )
        )
        for record in chain[:-1]:
            _summary(record)
    return tuple(sorted(entries, key=lambda e: (e.latest.recorded_at, e.subject), reverse=True))


def history(project: Project, subject: str) -> tuple[HistoryRevision, ...]:
    """Every revision of one subject, newest first. The first revision counts as changed."""
    records = catalog_records(project)
    chains = _chains(records)
    chain = chains.get(subject)
    if chain is None:
        raise ArtifactNotFound(f"artifact subject {subject!r} does not exist")
    usage = _usage(records, chains).get(subject, ())
    rows: list[HistoryRevision] = []
    previous: str | None = None
    for index, record in enumerate(chain):
        summary = _summary(record)
        rows.append(
            HistoryRevision(
                ordinal=index + 1,
                summary=summary,
                ideas=_links([record], "idea"),
                efforts=_links([record], "effort"),
                phases=_links([record], "phase"),
                latest=index == len(chain) - 1,
                content_changed=summary.digest != previous,
                pinned_by=tuple(
                    PinningBlueprint(use.phase, use.effort, (record["id"],))
                    for use in usage
                    if record["id"] in use.revisions
                ),
            )
        )
        previous = summary.digest
    return tuple(reversed(rows))


def _revision(records: Sequence[Record], revision: str) -> Record:
    for record in records:
        if record["record_type"] == ARTIFACT_TYPE and record["id"] == revision:
            return record
    raise ArtifactNotFound(f"artifact revision {revision} does not exist")


def _read(project: Project, record: Record) -> tuple[RevisionSummary, bytes]:
    summary = _summary(record)
    try:
        data = project.read_content(summary.digest)
    except StoreError as error:
        raise CorruptArtifact(f"artifact revision {summary.id}: {error}") from error
    if len(data) != summary.byte_count:
        raise CorruptArtifact(f"artifact revision {summary.id} has an incorrect byte count")
    return summary, data


def revision_content(project: Project, revision: str) -> RevisionContent:
    """The exact verified bytes of any revision, latest or superseded."""
    record = _revision(catalog_records(project), revision)
    summary, data = _read(project, record)
    return RevisionContent(summary.id, record["subject"], summary.format, data)


def _decode(summary: RevisionSummary, data: bytes) -> list[str]:
    try:
        return data.decode("utf-8").splitlines(keepends=True)
    except UnicodeDecodeError as error:
        raise CorruptArtifact(f"artifact revision {summary.id} is not valid UTF-8 text") from error


def _hunks(base: list[str], head: list[str]) -> tuple[tuple[Hunk, ...], int, int]:
    matcher = difflib.SequenceMatcher(None, base, head, autojunk=False)
    added = removed = 0
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            removed += i2 - i1
            added += j2 - j1
    hunks: list[Hunk] = []
    for group in matcher.get_grouped_opcodes(CONTEXT_LINES):
        lines: list[DiffLine] = []
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                lines.extend(DiffLine("context", text) for text in base[i1:i2])
                continue
            lines.extend(DiffLine("remove", text) for text in base[i1:i2])
            lines.extend(DiffLine("add", text) for text in head[j1:j2])
        base_from, base_to, head_from, head_to = (
            group[0][1],
            group[-1][2],
            group[0][3],
            group[-1][4],
        )
        hunks.append(
            Hunk(
                base_from + int(base_to > base_from),
                base_to - base_from,
                head_from + int(head_to > head_from),
                head_to - head_from,
                tuple(lines),
            )
        )
    return tuple(hunks), added, removed


def compare(project: Project, base: str, head: str) -> Comparison:
    """Compare two revisions of one subject by decoded lines."""
    records = catalog_records(project)
    base_record = _revision(records, base)
    head_record = _revision(records, head)
    subject = base_record["subject"]
    if subject != head_record["subject"]:
        raise SubjectMismatch(
            f"artifact revision {base} belongs to {subject!r} "
            f"and {head} belongs to {head_record['subject']!r}"
        )
    base_summary, base_data = _read(project, base_record)
    head_summary, head_data = _read(project, head_record)
    visual = base_summary.format in RASTER_FORMATS or head_summary.format in RASTER_FORMATS
    mode: CompareMode = "visual" if visual else "text"
    identical = base_summary.digest == head_summary.digest
    base_lines = [] if base_summary.format in RASTER_FORMATS else _decode(base_summary, base_data)
    head_lines = [] if head_summary.format in RASTER_FORMATS else _decode(head_summary, head_data)
    if identical or visual:
        return Comparison(subject, base_summary, head_summary, mode, identical, 0, 0, ())
    hunks, added, removed = _hunks(base_lines, head_lines)
    return Comparison(subject, base_summary, head_summary, mode, False, added, removed, hunks)
