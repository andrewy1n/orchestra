from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from canon_support import create, make_project

from orchestra.canon.content import content_digest
from orchestra.canon.project import Project
from orchestra.canon.revision import with_revision
from orchestra.canon.sections import body_sections
from orchestra.score.planning.artifact_records import associate, publish
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.views.read import artifacts
from orchestra.views.read.artifacts import (
    ArtifactNotFound,
    CorruptArtifact,
    DanglingPin,
    SubjectMismatch,
    UnsupportedFormat,
)

EFFORT = "alpha"
CONTRACT = """\
## Contract

### Requirements

- **R1:** One.

### Proof intent

- R1: A test.

## Implementation Plan

Build.
"""
PHASE_BODY = "## Problem\n\nP\n\n## Approach\n\nA\n\n## Exit criteria\n\nE\n\n## Landing\n"


@pytest.fixture
def project(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "repo")
    create(project, "score:effort", EFFORT, {"goal": "Ship", "kind": "deliver"})
    return project


def _publish(
    project: Project,
    subject: str,
    name: str,
    data: bytes,
    supersedes: str | None = None,
    **links: str,
) -> str:
    return publish(project, subject, Path(name), data, supersedes=supersedes, **links)["id"]


def _idea(project: Project, subject: str) -> None:
    create(project, "composer:idea", subject, {"status": "open", "kind": "deliver"}, "text\n")


def _plan(project: Project, phase: str, pins: list[str], contents: dict[str, bytes]) -> None:
    record = create(
        project,
        "score:phase",
        phase,
        {"title": phase, "ordinal": 1, "effort": EFFORT},
        PHASE_BODY,
    )
    project.update(record["id"], transition="in_progress")
    create(
        project,
        "score:blueprint",
        phase,
        {
            "phase": phase,
            "effort": EFFORT,
            "domain": "general",
            "requirements": ["R1"],
            "artifact_pins": pins,
            "protected_paths": [],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(
                body_sections(CONTRACT)["Contract"], pinned_contents=contents
            ),
        },
        CONTRACT,
    )


def _edit_payload(project: Project, record_id: str, field: str, value: object) -> None:
    with closing(sqlite3.connect(project.store_path / "canon.db")) as db, db:
        (record_json,) = db.execute(
            "SELECT record_json FROM records WHERE record_id = ?", (record_id,)
        ).fetchone()
        record = json.loads(record_json)
        if value is None:
            record["payload"].pop(field, None)
        else:
            record["payload"][field] = value
        record = with_revision(record)
        db.execute(
            "UPDATE records SET payload_json = ?, record_json = ?, revision = ?"
            " WHERE record_id = ?",
            (json.dumps(record["payload"]), json.dumps(record), record["revision"], record_id),
        )


def test_library_lists_each_subject_once_newest_first(project: Project) -> None:
    first = _publish(project, "older", "older.md", b"a")
    _publish(project, "newer", "newer.html", b"<p>x</p>", title="Newer")
    second = _publish(project, "older", "older.md", b"b", supersedes=first)

    entries = artifacts.library(project)

    assert [entry.subject for entry in entries] == ["older", "newer"]
    older = entries[0]
    assert older.latest.id == second
    assert (older.latest.format, older.latest.byte_count) == ("markdown", 1)
    assert older.revision_count == 2
    assert entries[1].latest.title == "Newer"


def test_library_unions_links_over_all_revisions(project: Project) -> None:
    for subject in ("i1", "i2"):
        _idea(project, subject)
    for subject in ("e1", "e2"):
        create(project, "score:effort", subject, {"goal": "Ship", "kind": "deliver"})
    create(project, "score:phase", "p1", {"title": "p1", "ordinal": 1, "effort": "e2"}, PHASE_BODY)
    first = _publish(project, "page", "page.md", b"a", idea="i1", effort="e1")
    second = associate(project, first, idea="i2")["id"]
    _publish(project, "page", "page.md", b"b", supersedes=second, effort="e2", phase="p1")

    [entry] = artifacts.library(project)

    assert entry.ideas == ("i1", "i2")
    assert entry.efforts == ("e1", "e2")
    assert entry.phases == ("p1",)


def test_library_follows_a_new_publish_and_pin_without_restart(project: Project) -> None:
    pin = _publish(project, "page", "page.md", b"a")
    assert artifacts.library(project)[0].pinned_by == ()

    _plan(project, "p1", [pin], {pin: b"a"})
    newer = _publish(project, "page", "page.md", b"b", supersedes=pin)

    [entry] = artifacts.library(project)
    assert entry.latest.id == newer
    assert [(use.phase, use.effort, use.revisions) for use in entry.pinned_by] == [
        ("p1", EFFORT, (pin,))
    ]


def test_library_counts_only_active_blueprints(project: Project) -> None:
    pin = _publish(project, "page", "page.md", b"a")
    _plan(project, "p1", [pin], {pin: b"a"})
    blueprint = project.list("score:blueprint")[0]
    project.supersede(blueprint["id"], record_type="score:blueprint", payload={"artifact_pins": []})

    [entry] = artifacts.library(project)

    assert entry.pinned_by == ()


def test_library_fails_on_a_pin_that_names_no_artifact_revision(project: Project) -> None:
    pin = _publish(project, "page", "page.md", b"a")
    _plan(project, "p1", [pin], {pin: b"a"})
    with closing(sqlite3.connect(project.store_path / "canon.db")) as db, db:
        db.execute("DELETE FROM records WHERE record_id = ?", (pin,))

    with pytest.raises(DanglingPin, match=rf"blueprint rec-[0-9a-f-]+ for p1 pins {pin}"):
        artifacts.library(project)


def test_library_fails_on_a_revision_with_a_missing_digest_naming_it(project: Project) -> None:
    revision = _publish(project, "page", "page.md", b"a")
    _edit_payload(project, revision, "digest", None)

    with pytest.raises(CorruptArtifact, match=revision):
        artifacts.library(project)


def test_library_fails_on_an_unsupported_format_naming_it(project: Project) -> None:
    revision = _publish(project, "page", "page.md", b"a")
    _edit_payload(project, revision, "format", "pdf")

    with pytest.raises(UnsupportedFormat, match=revision):
        artifacts.library(project)


def test_history_numbers_from_the_first_publish_and_marks_content_changes(
    project: Project,
) -> None:
    first = _publish(project, "page", "page.md", b"a")
    _idea(project, "i1")
    linked = associate(project, first, idea="i1")["id"]
    last = _publish(project, "page", "page.md", b"b", supersedes=linked)
    _plan(project, "p1", [first], {first: b"a"})

    rows = artifacts.history(project, "page")

    assert [(row.ordinal, row.summary.id) for row in rows] == [(3, last), (2, linked), (1, first)]
    assert [row.latest for row in rows] == [True, False, False]
    assert [row.content_changed for row in rows] == [True, False, True]
    assert [len(row.pinned_by) for row in rows] == [0, 0, 1]
    assert rows[2].pinned_by[0].revisions == (first,)
    assert rows[1].ideas == ("i1",)


def test_history_of_an_unknown_subject_is_not_found(project: Project) -> None:
    with pytest.raises(ArtifactNotFound, match="nope"):
        artifacts.history(project, "nope")


def test_revision_content_returns_latest_and_superseded_bytes(project: Project) -> None:
    first = _publish(project, "page", "page.md", b"old")
    second = _publish(project, "page", "page.md", b"new", supersedes=first)

    assert artifacts.revision_content(project, first).data == b"old"
    latest = artifacts.revision_content(project, second)
    assert (latest.data, latest.subject, latest.format) == (b"new", "page", "markdown")


def test_revision_content_names_an_unknown_revision(project: Project) -> None:
    with pytest.raises(ArtifactNotFound, match="rec-missing"):
        artifacts.revision_content(project, "rec-missing")


def test_revision_content_rejects_a_byte_count_mismatch(project: Project) -> None:
    revision = _publish(project, "page", "page.md", b"abc")
    _edit_payload(project, revision, "byte_count", 99)

    with pytest.raises(CorruptArtifact, match=f"{revision}.*byte count"):
        artifacts.revision_content(project, revision)


def test_revision_content_rejects_a_digest_with_no_stored_bytes(project: Project) -> None:
    revision = _publish(project, "page", "page.md", b"abc")
    _edit_payload(project, revision, "digest", "sha256:" + "0" * 64)

    with pytest.raises(CorruptArtifact, match=revision):
        artifacts.revision_content(project, revision)


def _apply(base: str, hunks: tuple[artifacts.Hunk, ...]) -> str:
    lines = base.splitlines(keepends=True)
    out: list[str] = []
    cursor = 0
    for hunk in hunks:
        start = hunk.base_start - 1 if hunk.base_count else hunk.base_start
        out.extend(lines[cursor:start])
        out.extend(line.text for line in hunk.lines if line.kind != "remove")
        cursor = start + hunk.base_count
    out.extend(lines[cursor:])
    return "".join(out)


def test_compare_returns_hunks_that_reproduce_head(project: Project) -> None:
    base_text = "".join(f"line {n}\n" for n in range(30))
    head_text = (
        base_text.replace("line 3\n", "three\n")
        .replace("line 25\n", "")
        .replace("line 28\n", "line 28\nextra\n")
    )
    base = _publish(project, "page", "page.md", base_text.encode())
    head = _publish(project, "page", "page.md", head_text.encode(), supersedes=base)

    result = artifacts.compare(project, base, head)

    assert (result.mode, result.identical, result.subject) == ("text", False, "page")
    assert (result.added, result.removed) == (2, 2)
    assert len(result.hunks) == 2
    assert _apply(base_text, result.hunks) == head_text


def test_compare_of_equal_digests_is_identical_with_no_hunks(project: Project) -> None:
    base = _publish(project, "page", "page.md", b"same")
    _idea(project, "i1")
    head = associate(project, base, idea="i1")["id"]

    result = artifacts.compare(project, base, head)

    assert result.identical
    assert result.hunks == ()
    assert (result.added, result.removed) == (0, 0)


def test_compare_of_raster_revisions_is_visual_with_no_hunks(project: Project) -> None:
    from io import BytesIO

    from PIL import Image

    def png(color: str) -> bytes:
        buffer = BytesIO()
        Image.new("RGB", (2, 2), color).save(buffer, "PNG")
        return buffer.getvalue()

    base = _publish(project, "shot", "shot.png", png("red"))
    head = _publish(project, "shot", "shot.png", png("blue"), supersedes=base)

    result = artifacts.compare(project, base, head)

    assert (result.mode, result.identical, result.hunks) == ("visual", False, ())


def test_compare_rejects_revisions_of_different_subjects_naming_both(project: Project) -> None:
    left = _publish(project, "left", "left.md", b"a")
    right = _publish(project, "right", "right.md", b"b")

    with pytest.raises(SubjectMismatch, match=r"'left'.*'right'"):
        artifacts.compare(project, left, right)


def test_compare_names_an_unknown_revision(project: Project) -> None:
    base = _publish(project, "page", "page.md", b"a")

    with pytest.raises(ArtifactNotFound, match="rec-missing"):
        artifacts.compare(project, base, "rec-missing")


def test_compare_names_a_revision_with_undecodable_text(project: Project) -> None:
    base = _publish(project, "page", "page.txt", b"a")
    head = _publish(project, "page", "page.txt", b"b", supersedes=base)
    data = b"\xff\xfe"
    digest = content_digest(data)
    with closing(sqlite3.connect(project.store_path / "canon.db")) as db, db:
        db.execute("INSERT INTO content VALUES (?, ?)", (digest, data))
    _edit_payload(project, head, "digest", digest)
    _edit_payload(project, head, "byte_count", len(data))

    with pytest.raises(CorruptArtifact, match=head):
        artifacts.compare(project, base, head)
