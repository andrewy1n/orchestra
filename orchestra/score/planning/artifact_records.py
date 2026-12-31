"""Author and retrieve immutable Score artifact revisions."""

from __future__ import annotations

import json
import zlib
from collections import defaultdict
from collections.abc import Iterator, Sequence
from pathlib import Path
from xml.etree import ElementTree

from orchestra.canon.content import content_digest
from orchestra.canon.errors import StaleWriteError, StoreError
from orchestra.canon.payload_view import payload_field, payload_items
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.canon.validation import TransitionError
from orchestra.tools.image_validation import validate_image

ARTIFACT_TYPE = "score:artifact"
FORMATS = ("markdown", "html", "mermaid", "json", "text", "svg", "png", "jpeg", "webp")
_ALIASES = {"md": "markdown", "htm": "html", "mmd": "mermaid", "txt": "text", "jpg": "jpeg"}
_PNG_DEPTHS = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
_PNG_CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
_ADAM7 = (
    (0, 0, 8, 8),
    (4, 0, 8, 8),
    (0, 4, 4, 8),
    (2, 0, 4, 4),
    (0, 2, 2, 4),
    (1, 0, 2, 2),
    (0, 1, 1, 2),
)


def _png_row_sizes(width: int, height: int, bits: int, interlaced: int) -> Iterator[int]:
    for x, y, dx, dy in _ADAM7 if interlaced else ((0, 0, 1, 1),):
        if width > x:
            columns = (width - x + dx - 1) // dx
            for _ in range(y, height, dy):
                yield 1 + (columns * bits + 7) // 8


def _valid_png_stream(chunks: list[bytes], rows: Iterator[int]) -> bool:
    decoder = zlib.decompressobj()
    remaining = 0
    try:
        for chunk in chunks:
            pending = chunk
            while pending:
                decoded = decoder.decompress(pending, 65536)
                pending = decoder.unconsumed_tail
                if decoder.unused_data:
                    return False
                offset = 0
                while offset < len(decoded):
                    if remaining == 0:
                        remaining = next(rows, 0)
                        if not remaining or decoded[offset] > 4:
                            return False
                    consumed = min(remaining, len(decoded) - offset)
                    offset += consumed
                    remaining -= consumed
    except zlib.error as exc:
        raise StoreError(f"malformed png artifact: {exc}") from exc
    return decoder.eof and remaining == 0 and next(rows, None) is None


def _valid_png(data: bytes) -> bool:
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        return False
    if len(data) < 33 or data[8:16] != b"\x00\x00\x00\x0dIHDR":
        return False
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    depth, color, compression, filtering, interlaced = data[24:29]
    if (
        not (0 < width < 2**31 and 0 < height < 2**31)
        or depth not in _PNG_DEPTHS.get(color, ())
        or compression
        or filtering
        or interlaced not in (0, 1)
    ):
        return False
    offset = 8
    chunks: list[bytes] = []
    palette = False
    image_ended = False
    while offset + 12 <= len(data):
        size = int.from_bytes(data[offset : offset + 4], "big")
        end = offset + 12 + size
        if end > len(data):
            return False
        chunk = data[offset + 4 : end - 4]
        if zlib.crc32(chunk) != int.from_bytes(data[end - 4 : end], "big"):
            return False
        kind = chunk[:4]
        if kind == b"IEND":
            rows = _png_row_sizes(width, height, depth * _PNG_CHANNELS[color], interlaced)
            return size == 0 and end == len(data) and _valid_png_stream(chunks, rows)
        if kind == b"IDAT":
            if image_ended or (color == 3 and not palette):
                return False
            chunks.append(chunk[4:])
        else:
            image_ended = bool(chunks)
            if kind == b"PLTE":
                limit = 2**depth if color == 3 else 256
                if palette or chunks or color in (0, 4) or size % 3 or not 0 < size <= 3 * limit:
                    return False
                palette = True
            elif offset != 8 and not kind[0] & 32:
                return False
        offset = end
    return False


def _invalid_json_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant {value}")


def publication_format(path: Path, data: bytes, format_name: str | None = None) -> str:
    candidate = (format_name if format_name is not None else path.suffix[1:]).lower()
    selected = _ALIASES.get(candidate, candidate)
    if selected not in FORMATS:
        raise StoreError(f"unsupported artifact format {candidate!r}")
    _validate(data, selected)
    return selected


def _validate(data: bytes, format_name: str) -> None:
    if format_name == "png":
        if not _valid_png(data):
            raise StoreError("malformed png artifact")
        return
    if format_name in {"jpeg", "webp"}:
        try:
            validate_image(data, format_name.upper())
        except ValueError as exc:
            raise StoreError(f"malformed {format_name} artifact: {exc}") from exc
        return
    try:
        text = data.decode("utf-8-sig")
        if "\0" in text:
            raise ValueError("text contains NUL bytes")
        if format_name == "json":
            json.loads(text, parse_constant=_invalid_json_constant)
        elif format_name == "svg":
            if "<!DOCTYPE" in text:
                raise ValueError("SVG document types are unsupported")
            root = ElementTree.fromstring(text)
            if root.tag not in {"svg", "{http://www.w3.org/2000/svg}svg"}:
                raise ValueError("expected an SVG root element")
    except (ValueError, ElementTree.ParseError, RecursionError) as exc:
        raise StoreError(f"malformed {format_name} artifact: {exc}") from exc


def _active_revision(project: Project, record_id: str) -> Record:
    record = project.get(record_id, ARTIFACT_TYPE)
    if record["lifecycle_state"] != "active":
        raise StaleWriteError(f"stale artifact revision {record_id}: already superseded")
    return record


def _supersede(
    project: Project, record: Record, payload: JsonObject, content: bytes | None = None
) -> Record:
    try:
        return project.supersede(
            record["id"],
            record_type=ARTIFACT_TYPE,
            payload=payload,
            expected_revision=record["revision"],
            content=content,
        )["record"]
    except TransitionError as exc:
        raise StaleWriteError(f"stale artifact revision {record['id']}: {exc}") from exc


def _links(idea: str | None, effort: str | None, phase: str | None) -> JsonObject:
    links: JsonObject = {}
    for key, value in (("idea", idea), ("effort", effort), ("phase", phase)):
        if value is not None:
            if not value.strip():
                raise StoreError(f"artifact {key} subject must not be empty")
            links[key] = value
    return links


def publish(
    project: Project,
    subject: str,
    path: Path,
    data: bytes,
    *,
    title: str | None = None,
    format_name: str | None = None,
    supersedes: str | None = None,
    idea: str | None = None,
    effort: str | None = None,
    phase: str | None = None,
) -> Record:
    prior = _active_revision(project, supersedes) if supersedes is not None else None
    if prior is not None and prior["subject"] != subject:
        raise StoreError(f"artifact revision {supersedes} belongs to {prior['subject']!r}")
    if title is None:
        stored_title = path.stem if prior is None else payload_field(prior, "title")
        title = stored_title if isinstance(stored_title, str) else None
    if title is None or not title.strip():
        raise StoreError("artifact title must not be empty")
    payload: JsonObject = {
        **_links(idea, effort, phase),
        "title": title,
        "format": publication_format(path, data, format_name),
        "digest": content_digest(data),
        "byte_count": len(data),
    }
    if prior is not None:
        return _supersede(project, prior, payload, data)
    return project.create(record_type=ARTIFACT_TYPE, subject=subject, payload=payload, content=data)


def associate(
    project: Project,
    record_id: str,
    *,
    idea: str | None = None,
    effort: str | None = None,
    phase: str | None = None,
) -> Record:
    links = _links(idea, effort, phase)
    if not links:
        raise StoreError("associate requires at least one of --idea, --effort, or --phase")
    return _supersede(project, _active_revision(project, record_id), links)


def metadata(record: Record) -> JsonObject:
    supersedes: list[JsonValue] = [*(record.get("relationships") or {}).get("supersedes", [])]
    return {
        **dict(payload_items(record)),
        "id": record["id"],
        "subject": record["subject"],
        "supersedes": supersedes,
    }


def current_artifacts(project: Project) -> list[Record]:
    return sorted(
        (record for record in project.list(ARTIFACT_TYPE) if record["lifecycle_state"] == "active"),
        key=lambda record: record["subject"],
    )


def history(project: Project, subject: str) -> list[Record]:
    record = project.resolve(ARTIFACT_TYPE, subject)
    records = [record]
    while predecessors := (record.get("relationships") or {}).get("supersedes"):
        record = project.get(predecessors[0], ARTIFACT_TYPE)
        records.append(record)
    return records


def export(project: Project, selector: str, *, by_id: bool) -> bytes:
    record = (
        project.get(selector, ARTIFACT_TYPE) if by_id else project.resolve(ARTIFACT_TYPE, selector)
    )
    digest = payload_field(record, "digest")
    if not isinstance(digest, str):
        raise StoreError(f"artifact revision {record['id']} has no content digest")
    data = project.read_content(digest)
    if len(data) != payload_field(record, "byte_count"):
        raise StoreError(f"artifact revision {record['id']} has an incorrect byte count")
    return data


class BrokenArtifactChain(StoreError):
    """The revisions of an artifact subject do not form one chain."""


def artifact_chains(records: Sequence[Record]) -> dict[str, tuple[Record, ...]]:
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
                raise BrokenArtifactChain(
                    f"artifact revision {record['id']} forks the history of {subject!r}"
                )
            else:
                successors[predecessors[0]] = record
        ordered = roots[:1]
        while ordered and ordered[-1]["id"] in successors:
            ordered.append(successors[ordered[-1]["id"]])
        if len(roots) != 1 or len(ordered) != len(group):
            raise BrokenArtifactChain(
                f"artifact subject {subject!r} has a broken revision chain: "
                + ", ".join(sorted(ids))
            )
        chains[subject] = tuple(ordered)
    return chains


def latest_revisions(records: Sequence[Record]) -> dict[str, tuple[str, int]]:
    """The latest revision id and ordinal of each artifact subject."""
    return {
        subject: (chain[-1]["id"], len(chain))
        for subject, chain in artifact_chains(records).items()
    }
