from __future__ import annotations

import base64
import json
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from orchestra.canon.backend import open_backend
from orchestra.canon.errors import StaleWriteError
from orchestra.canon.project import Project, open_store
from orchestra.canon.sync import init_store
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.validation import ValidationError
from orchestra.cli import main
from orchestra.score.planning.artifact_records import ARTIFACT_TYPE, export, publish
from orchestra.score.planning.templates import blueprint_scaffold

_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR42mNgYGAAAAAEAAHI6uv5AAAAAElFTkSuQmCC"
)
_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4nICIs"
    "IxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIy"
    "MjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCAABAAEDASIAAhEBAxEB/8QAFQABAQAAAAAAAAAAAAAAAAAA"
    "AAj/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFAEBAAAAAAAAAAAAAAAAAAAAAP/EABQRAQAAAAAAAAAAAAAAAAAA"
    "AAD/2gAMAwEAAhEDEQA/AJ/AB//Z"
)
_WEBP = base64.b64decode("UklGRiQAAABXRUJQVlA4IBgAAAAwAQCdASoBAAEAAUAmJaQAA3AA/v02aAA=")


def _replace_idat(data: bytes) -> bytes:
    chunk = b"IDAT" + data
    return (
        _PNG[:33]
        + len(data).to_bytes(4, "big")
        + chunk
        + zlib.crc32(chunk).to_bytes(4, "big")
        + _PNG[-12:]
    )


def _jpeg_with_invalid_scan(data: bytes) -> bytes:
    start = data.find(b"\xff\xda")
    scan = start + 2 + int.from_bytes(data[start + 2 : start + 4], "big")
    return data[:scan] + b"\x55" * (len(data) - scan - 2) + b"\xff\xd9"


def _webp_with_invalid_payload(data: bytes) -> bytes:
    return data[:30] + b"\x55" * (len(data) - 30)


@pytest.fixture
def project(tmp_path: Path) -> Project:
    store = tmp_path / ".canon"
    init_store(open_backend(store), ["score", "composer"])
    return open_store(tmp_path, store=store)


def _run(project: Project, *args: str) -> int:
    return main(["artifact", *args, "--store", str(project.project_root)])


def _seed_links(project: Project) -> None:
    project.create(
        record_type="composer:idea",
        subject="prototype",
        payload={"status": "open", "kind": "deliver"},
    )
    project.create(record_type="score:effort", subject="alpha", payload={"goal": "Prototype"})
    phase_sections = project.schemas().types["score:phase"].sections
    project.create(
        record_type="score:phase",
        subject="p1",
        payload={"title": "Prototype", "ordinal": 1, "effort": "alpha"},
        body="\n\n".join(f"## {section}\n\nPrototype." for section in phase_sections),
    )


def test_alternatives_association_and_revision_export(
    project: Project, capsysbinary: pytest.CaptureFixture[bytes]
) -> None:
    path = project.project_root / "proposal.MD"
    initial = b"# Prototype\r\n\r\nOriginal proposal.\r\n"
    path.write_bytes(initial)
    assert _run(project, "publish", "layout-a", str(path), "--title", "Proposal A") == 0
    first = json.loads(capsysbinary.readouterr().out)
    assert first == {
        "subject": "layout-a",
        "id": first["id"],
        "title": "Proposal A",
        "format": "markdown",
        "digest": first["digest"],
        "byte_count": len(initial),
        "supersedes": [],
    }
    assert first["digest"].startswith("sha256:")
    assert _run(project, "publish", "layout-b", str(path), "--format", "md") == 0
    alternate = json.loads(capsysbinary.readouterr().out)
    assert alternate["digest"] == first["digest"]
    assert alternate["id"] != first["id"]

    _seed_links(project)
    assert (
        _run(
            project,
            "associate",
            first["id"],
            "--idea",
            "prototype",
            "--effort",
            "alpha",
            "--phase",
            "p1",
        )
        == 0
    )
    linked = json.loads(capsysbinary.readouterr().out)
    assert linked == {
        **first,
        "id": linked["id"],
        "supersedes": [first["id"]],
        "idea": "prototype",
        "effort": "alpha",
        "phase": "p1",
    }
    assert linked["id"] != first["id"]
    path.write_bytes(b"# Revised proposal\n")
    assert _run(project, "publish", "layout-a", str(path), "--supersede", linked["id"]) == 0
    revised = json.loads(capsysbinary.readouterr().out)
    assert revised["supersedes"] == [linked["id"]]
    assert revised["title"] == "Proposal A"
    assert revised["phase"] == "p1"
    assert revised["digest"] != first["digest"]
    path.unlink()

    assert _run(project, "history", "layout-a") == 0
    assert json.loads(capsysbinary.readouterr().out) == [revised, linked, first]
    assert _run(project, "list") == 0
    assert json.loads(capsysbinary.readouterr().out) == [revised, alternate]
    assert _run(project, "export", "--id", first["id"]) == 0
    assert capsysbinary.readouterr().out == initial
    assert _run(project, "export", "layout-a") == 0
    assert capsysbinary.readouterr().out == b"# Revised proposal\n"

    blueprint: JsonObject = {
        "phase": "p1",
        "effort": "alpha",
        "domain": "general",
        "requirements": ["R1"],
        "contract_sha256": first["digest"],
        "template_version": 1,
    }
    for wrong_pin in ("layout-a", project.resolve("score:effort", "alpha")["id"]):
        with pytest.raises(ValidationError, match="score:artifact"):
            project.create(
                record_type="score:blueprint",
                subject="p1",
                payload={**blueprint, "artifact_pins": [wrong_pin]},
                body=blueprint_scaffold(version=1),
            )
    project.create(
        record_type="score:blueprint",
        subject="p1",
        payload={**blueprint, "artifact_pins": [first["id"]]},
        body=blueprint_scaffold(version=1),
    )
    assert project.validate() == []


@pytest.mark.parametrize(
    ("suffix", "data", "format_name"),
    [
        ("htm", b"<p>HTML</p>\r\n", "html"),
        ("mmd", b"flowchart LR\n  A --> B\n", "mermaid"),
        ("json", b'{ "a": 1 }\r\n', "json"),
        ("txt", "Unicode \u2603\r\n".encode(), "text"),
        ("svg", b'<svg xmlns="http://www.w3.org/2000/svg"/>', "svg"),
        ("png", _PNG, "png"),
        ("jpg", _JPEG, "jpeg"),
        ("webp", _WEBP, "webp"),
    ],
)
def test_supported_formats_round_trip_exactly(
    project: Project,
    capsysbinary: pytest.CaptureFixture[bytes],
    monkeypatch: pytest.MonkeyPatch,
    suffix: str,
    data: bytes,
    format_name: str,
) -> None:
    path = project.project_root / f"source.{suffix}"
    path.write_bytes(data)
    assert _run(project, "publish", "sample", str(path)) == 0
    record = json.loads(capsysbinary.readouterr().out)
    assert record["format"] == format_name
    assert record["byte_count"] == len(data)
    target = project.project_root / "exported"
    monkeypatch.setenv("ORCHESTRA_JOB", "1")
    assert _run(project, "export", "--id", record["id"], "--output", str(target)) == 0
    assert target.read_bytes() == data
    assert capsysbinary.readouterr().out == b""


@pytest.mark.parametrize(
    ("suffix", "data", "message"),
    [
        ("mp4", b"video", "unsupported"),
        ("md", b"\xff", "malformed markdown"),
        ("json", b"NaN", "malformed json"),
        ("json", b"{", "malformed json"),
        ("svg", b"<html/>", "malformed svg"),
        ("png", _PNG[:-1], "malformed png"),
        ("png", _replace_idat(b"invalid zlib stream"), "malformed png"),
        ("png", _replace_idat(zlib.compress(b"\x05\x00\x00\x00")), "malformed png"),
        ("png", _replace_idat(zlib.compress(b"\x00\x00")), "malformed png"),
        ("jpg", b"\xff\xd8\xff\xd9", "malformed jpeg"),
        ("jpg", _JPEG[:-4] + _JPEG[-2:], "malformed jpeg"),
        ("jpg", _jpeg_with_invalid_scan(_JPEG), "malformed jpeg"),
        ("webp", b"RIFF\0\0\0\0WEBP", "malformed webp"),
        ("webp", _WEBP[:30] + bytes([_WEBP[30] ^ 0xFF]) + _WEBP[31:], "malformed webp"),
        ("webp", _webp_with_invalid_payload(_WEBP), "malformed webp"),
    ],
)
def test_invalid_input_does_not_publish(
    project: Project, capsys: pytest.CaptureFixture[str], suffix: str, data: bytes, message: str
) -> None:
    path = project.project_root / f"invalid.{suffix}"
    path.write_bytes(data)
    token = project.change_token()
    assert _run(project, "publish", "invalid", str(path)) == 2
    assert message in capsys.readouterr().err
    assert project.change_token() == token
    assert project.list(ARTIFACT_TYPE) == []


def test_links_and_stale_writes_fail_without_changing_head(
    project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    path = project.project_root / "outline.txt"
    path.write_text("Outline")
    assert _run(project, "publish", "outline", str(path)) == 0
    first = json.loads(capsys.readouterr().out)
    _seed_links(project)
    assert _run(project, "associate", first["id"], "--effort", "alpha") == 0
    head = json.loads(capsys.readouterr().out)
    token = project.change_token()

    for args, message in [
        (("publish", "other", str(path.with_name("missing.txt"))), "input must be a file"),
        (("publish", "outline", str(path)), "another active"),
        (("publish", "other", str(path), "--idea", "missing"), "composer:idea"),
        (("publish", "outline", str(path), "--supersede", first["id"]), "stale artifact"),
        (("associate", first["id"], "--phase", "p1"), "stale artifact"),
        (("associate", head["id"], "--phase", "missing"), "score:phase"),
        (("associate", head["id"], "--phase", ""), "phase subject must not be empty"),
        (("history", "missing"), "unknown record"),
        (("export", "--id", "rec-00000000-0000-4000-8000-000000000000"), "unknown record"),
    ]:
        assert _run(project, *args) == 2
        assert message in capsys.readouterr().err
        assert project.change_token() == token

    with pytest.raises(ValidationError, match="contents are versioned"):
        project.update(head["id"], payload={"title": "Changed in place"})
    assert project.resolve(ARTIFACT_TYPE, "outline")["id"] == head["id"]


def test_concurrent_publications_from_same_revision(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = project.project_root / "original.txt"
    first = publish(project, "outline", original, b"Original")
    alternatives = [project.project_root / "left.txt", project.project_root / "right.txt"]
    get = Project.get
    ready = Barrier(len(alternatives))

    def read_together(store: Project, record_id: str, record_type: str | None = None) -> Record:
        record = get(store, record_id, record_type)
        ready.wait(timeout=10)
        return record

    def revise(path: Path) -> str:
        return publish(project, "outline", path, path.stem.encode(), supersedes=first["id"])["id"]

    winners: list[str] = []
    stale = 0
    with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=len(alternatives)) as pool:
        patch.setattr(Project, "get", read_together)
        futures = [pool.submit(revise, path) for path in alternatives]
        for future in futures:
            try:
                winners.append(future.result())
            except StaleWriteError:
                stale += 1

    assert stale == 1
    assert winners == [project.resolve(ARTIFACT_TYPE, "outline")["id"]]
    assert len(project.list(ARTIFACT_TYPE)) == 2
    assert export(project, first["id"], by_id=True) == b"Original"
