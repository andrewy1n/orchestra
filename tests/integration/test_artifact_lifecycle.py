from __future__ import annotations

import base64
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import pytest

from orchestra.canon.content import content_digest

SCHEMAS = "score,conductor,tuner,composer"
ORCHESTRA = [sys.executable, "-m", "orchestra.cli"]
CANON = [sys.executable, "-m", "orchestra.canon"]
TEXT = b"# Layout\n\nApproved notes.\r\n"
REVISED_TEXT = b"# Layout\n\nNEWER-PIN-SENTINEL\n"
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR42mNgYGAAAAAEAAHI6uv5AAAAAElFTkSuQmCC"
)
REVISED_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAIAAACQd1PeAAAADElEQVR4nGP4z8AAAAMBAQDJ/pLvAAAAAElFTkSuQmCC"
)
PHASE = "layout"
ITEM = "review-layout"
EFFORT = "alpha"
CONTRACT = """### Requirements

- **R1:** review the approved originals

### Proof intent

- R1: tests/integration/test_artifact_lifecycle.py

### Non-goals

- none"""
BLUEPRINT_BODY = f"""## Contract

{CONTRACT}

## Implementation Plan

### Touchpoints

- README.md

### Local decisions

- none

### Risks and open questions

- none

## Architecture Updates

none
"""
GITIGNORE = """.write.lock
.canon/canon.db
.canon/canon.db-*
.canon/backups/
.worktrees/
"""


def _env() -> dict[str, str]:
    env = dict(os.environ)
    for name in ("CANON_STORE", "ORCHESTRA_STORE", "CANON_READONLY"):
        env.pop(name, None)
    return env


def _git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args], capture_output=True, text=True, check=False
    )
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def _run(argv: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(argv, cwd=cwd, env=_env(), capture_output=True, text=True, check=False)


def _run_bytes(argv: list[str], cwd: Path) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(argv, cwd=cwd, env=_env(), capture_output=True, check=False)


def _canon(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _run([*CANON, "--root", str(root), *args], root)


def _orchestra_text(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _run([*ORCHESTRA, *args], root)


def _orchestra_ok(root: Path, *args: str) -> str:
    result = _orchestra_text(root, *args)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def _json_object(text: str) -> dict[str, object]:
    loaded: object = json.loads(text)
    assert isinstance(loaded, dict)
    narrowed: dict[str, object] = {}
    for key, value in loaded.items():
        assert isinstance(key, str)
        narrowed[key] = value
    return narrowed


def _record_id(payload: dict[str, object]) -> str:
    record_id = payload["id"]
    assert isinstance(record_id, str)
    return record_id


def _init_checkout(root: Path) -> None:
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "lifecycle@example.com")
    _git(root, "config", "user.name", "lifecycle")
    (root / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
    (root / "README.md").write_text("clean checkout\n", encoding="utf-8")
    (root / "orchestra.toml").write_text(
        '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n',
        encoding="utf-8",
    )
    initialized = _canon(root, "init", "--schemas", SCHEMAS)
    assert initialized.returncode == 0, initialized.stdout + initialized.stderr
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "init")


def _publish(root: Path, subject: str, path: Path, *extra: str) -> dict[str, object]:
    return _json_object(_orchestra_ok(root, "artifact", "publish", subject, str(path), *extra))


def _associate(root: Path, record_id: str) -> dict[str, object]:
    return _json_object(
        _orchestra_ok(
            root, "artifact", "associate", record_id, "--effort", EFFORT, "--phase", PHASE
        )
    )


def _export(root: Path, record_id: str) -> bytes:
    result = _run_bytes([*ORCHESTRA, "artifact", "export", "--id", record_id], root)
    assert result.returncode == 0, result.stderr.decode()
    return result.stdout


def _checkout_state(root: Path) -> tuple[str, str, str]:
    return (
        _git(root, "status", "--porcelain"),
        _git(root, "branch", "--list"),
        _git(root, "worktree", "list", "--porcelain"),
    )


def _assert_clean_checkout(root: Path, before: tuple[str, str, str]) -> None:
    after = _checkout_state(root)
    assert after[0] == ""
    assert after[1] == before[1]
    assert "phase/" not in after[1]
    assert after[2] == before[2]
    assert not (root / ".worktrees").exists()


def _create(root: Path, *args: str) -> None:
    created = _canon(root, "create", *args)
    assert created.returncode == 0, created.stdout + created.stderr


def _seed_plan(root: Path, text_pin: str, image_pin: str, body: Path) -> None:
    _create(
        root,
        "--type",
        "score:effort",
        "--subject",
        EFFORT,
        "--payload",
        json.dumps({"goal": "Review pins", "kind": "deliver"}),
    )
    _create(
        root,
        "--type",
        "score:phase",
        "--subject",
        PHASE,
        "--payload",
        json.dumps({"title": "Layout", "ordinal": 1, "effort": EFFORT}),
        "--body",
        "## Problem\n\nNeed a layout.\n\n## Approach\n\nPin it.\n\n## Exit criteria\n\nThe brief quotes it.\n",
    )
    digest = _orchestra_ok(
        root, "blueprint-hash", str(body), "--artifact-id", text_pin, "--artifact-id", image_pin
    ).strip()
    _create(
        root,
        "--type",
        "score:blueprint",
        "--subject",
        PHASE,
        "--payload",
        json.dumps(
            {
                "phase": PHASE,
                "effort": EFFORT,
                "domain": "general",
                "requirements": ["R1"],
                "artifact_pins": [text_pin, image_pin],
                "template_version": 1,
                "contract_sha256": digest,
            }
        ),
        "--body-file",
        str(body),
    )
    _create(
        root,
        "--type",
        "score:work-item",
        "--subject",
        ITEM,
        "--payload",
        json.dumps(
            {
                "title": "Review layout",
                "assignee": "agent",
                "effort": EFFORT,
                "phase": PHASE,
                "requirements": ["R1"],
                "depends_on": [],
            }
        ),
        "--body",
        "## Description\n\nReview the pins.\n\n## Approach\n\nExport the approved revisions.\n",
    )


def _review(root: Path, text_pin: str, image_pin: str) -> None:
    checked = _orchestra_ok(root, "blueprint", "check", "--phase", PHASE)
    assert "blueprint check passes" in checked
    brief = _orchestra_ok(root, "brief", ITEM)
    assert TEXT.decode().strip() in brief
    assert "NEWER-PIN-SENTINEL" not in brief
    assert f"orchestra artifact export --id {image_pin}" in brief
    assert _export(root, text_pin) == TEXT
    assert _export(root, image_pin) == PNG


def test_clean_store_round_trip_transfers_approved_originals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CANON_STORE", raising=False)
    monkeypatch.delenv("ORCHESTRA_STORE", raising=False)
    source = tmp_path / "source"
    target = tmp_path / "target"
    files = tmp_path / "files"
    files.mkdir()
    _init_checkout(source)
    _init_checkout(target)
    source_before = _checkout_state(source)
    target_before = _checkout_state(target)
    assert source_before[0] == ""
    assert target_before[0] == ""

    note = files / "note.md"
    image = files / "preview.png"
    note.write_bytes(TEXT)
    image.write_bytes(PNG)
    first_text = _publish(source, "note", note)
    first_image = _publish(source, "preview", image)
    assert first_text["subject"] == "note"
    assert first_image["format"] == "png"
    listed: object = json.loads(_orchestra_ok(source, "artifact", "list"))
    assert isinstance(listed, list)
    listed_ids: set[str] = set()
    for item in listed:
        assert isinstance(item, dict)
        assert "content" not in item
        assert "body" not in item
        listed_ids.add(_record_id(item))
    assert listed_ids == {_record_id(first_text), _record_id(first_image)}

    rejected = files / "clip.mp4"
    rejected.write_bytes(b"video")
    failed = _orchestra_text(source, "artifact", "publish", "clip", str(rejected))
    assert failed.returncode == 2
    assert "unsupported" in failed.stderr

    body = files / "blueprint.md"
    body.write_text(BLUEPRINT_BODY, encoding="utf-8")
    _seed_plan(source, _record_id(first_text), _record_id(first_image), body)
    text_pin = _record_id(_associate(source, _record_id(first_text)))
    image_pin = _record_id(_associate(source, _record_id(first_image)))
    digest = _orchestra_ok(
        source, "blueprint-hash", str(body), "--artifact-id", text_pin, "--artifact-id", image_pin
    ).strip()
    listed_blueprints = _json_object(
        _canon(source, "list", "--type", "score:blueprint", "--full").stdout
    )
    records = listed_blueprints["records"]
    assert isinstance(records, list)
    current = [
        record
        for record in records
        if isinstance(record, dict) and record.get("lifecycle_state") != "superseded"
    ]
    assert len(current) == 1
    blueprint = current[0]
    blueprint_id = blueprint["id"]
    revision = blueprint["revision"]
    assert isinstance(blueprint_id, str)
    assert isinstance(revision, str)
    superseded = _canon(
        source,
        "supersede",
        "--type",
        "score:blueprint",
        "--id",
        blueprint_id,
        "--expected-revision",
        revision,
        "--payload",
        json.dumps({"artifact_pins": [text_pin, image_pin], "contract_sha256": digest}),
    )
    assert superseded.returncode == 0, superseded.stdout + superseded.stderr

    note.write_bytes(REVISED_TEXT)
    image.write_bytes(REVISED_PNG)
    revised_text = _publish(source, "note", note, "--supersede", text_pin)
    revised_image = _publish(source, "preview", image, "--supersede", image_pin)
    assert _record_id(revised_text) != text_pin
    assert _record_id(revised_image) != image_pin
    _review(source, text_pin, image_pin)
    _assert_clean_checkout(source, source_before)

    backup_payload = _json_object(_canon(source, "backup").stdout)
    backup = backup_payload["backup"]
    assert isinstance(backup, str)
    dumped = files / "store.jsonl"
    exported = _canon(source, "export", "--out", str(dumped))
    assert exported.returncode == 0, exported.stdout + exported.stderr
    imported = _canon(target, "import", str(dumped))
    assert imported.returncode == 0, imported.stdout + imported.stderr
    _review(target, text_pin, image_pin)
    _assert_clean_checkout(target, target_before)

    with closing(sqlite3.connect(source / ".canon" / "canon.db", isolation_level=None)) as db:
        db.execute("DELETE FROM content WHERE digest=?", (content_digest(TEXT),))
    broken = _orchestra_text(source, "blueprint", "check", "--phase", PHASE)
    assert broken.returncode != 0
    assert text_pin in broken.stderr
    broken_brief = _orchestra_text(source, "brief", ITEM)
    assert broken_brief.returncode != 0
    assert text_pin in broken_brief.stderr

    restored = tmp_path / "restored"
    shutil.copytree(source, restored, ignore=shutil.ignore_patterns("canon.db*", "backups"))
    shutil.copyfile(backup, restored / ".canon" / "canon.db")
    _review(restored, text_pin, image_pin)
