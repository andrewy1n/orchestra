"""Author and retrieve immutable Score artifact revisions."""

from __future__ import annotations

import json
import zlib
from collections.abc import Iterator
from pathlib import Path
from xml.etree import ElementTree

from orchestra.canon.content import content_digest
from orchestra.canon.errors import StaleWriteError, StoreError
from orchestra.canon.payload_view import payload_field, payload_items
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.canon.validation import TransitionError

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


def _valid_jpeg(data: bytes) -> bool:
    if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        return False
    offset = 2
    has_frame = False
    while offset < len(data) - 4 and data[offset] == 0xFF:
        offset += 1
        if data[offset] == 0xFF:
            continue
        marker = data[offset]
        offset += 1
        size = int.from_bytes(data[offset : offset + 2], "big")
        if size < 2 or offset + size >= len(data) - 2:
            return False
        if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
            has_frame = size >= 11
        if marker == 0xDA:
            return has_frame and size >= 8
        offset += size
    return False


def _valid_webp(data: bytes) -> bool:
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return False
    if int.from_bytes(data[4:8], "little") + 8 != len(data):
        return False
    offset = 12
    has_image = False
    while offset + 8 <= len(data):
        kind = data[offset : offset + 4]
        size = int.from_bytes(data[offset + 4 : offset + 8], "little")
        start = offset + 8
        offset = start + size + size % 2
        if kind == b"VP8 " and size >= 10 and data[start + 3 : start + 6] == b"\x9d\x01\x2a":
            has_image = True
        if kind == b"VP8L" and size >= 5 and data[start : start + 1] == b"\x2f":
            has_image = True
        if (
            kind == b"ANMF"
            and size > 24
            and data[start + 16 : start + 20] in {b"ALPH", b"VP8 ", b"VP8L"}
        ):
            has_image = True
    return has_image and offset == len(data)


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
    binary_validator = {"png": _valid_png, "jpeg": _valid_jpeg, "webp": _valid_webp}.get(
        format_name
    )
    if binary_validator is not None:
        if not binary_validator(data):
            raise StoreError(f"malformed {format_name} artifact")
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
