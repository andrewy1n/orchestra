from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from orchestra.canon.content import content_digest
from orchestra.canon.workspace import Access, Workspace
from tests.integration.test_artifact_lifecycle import (
    BLUEPRINT_BODY,
    EFFORT,
    PHASE,
    REVISED_TEXT,
    TEXT,
    _associate,
    _canon,
    _create,
    _init_checkout,
    _orchestra_ok,
    _publish,
    _record_id,
)

SUBJECT = "library-flow"


def _browse(client: TestClient, original: str, pinned: str, latest: str) -> None:
    params = {"effort": EFFORT, "phase": PHASE}
    phase = client.get("/api/phase", params=params)
    assert phase.status_code == 200, phase.text
    assert phase.json()["detail"]["blueprint"]["artifact_pins"] == [
        {
            "revision": pinned,
            "subject": SUBJECT,
            "title": SUBJECT,
            "format": "markdown",
            "latest_revision": latest,
            "latest_ordinal": 3,
        }
    ]
    for response in (
        client.get("/api/artifact", params={**params, "path": f"{pinned}.md"}),
        client.get("/api/artifacts/content", params={"revision": pinned}),
    ):
        assert response.status_code == 200, response.text
        assert response.content == TEXT
        assert content_digest(response.content) == content_digest(TEXT)

    library = client.get("/api/artifacts")
    assert library.status_code == 200, library.text
    (entry,) = library.json()
    assert entry["latest"]["id"] == latest
    assert entry["latest"]["digest"] == content_digest(REVISED_TEXT)
    assert entry["revision_count"] == 3
    assert entry["efforts"] == [EFFORT]
    assert entry["phases"] == [PHASE]

    history = client.get("/api/artifacts/history", params={"subject": SUBJECT})
    assert history.status_code == 200, history.text
    assert [
        (row["summary"]["id"], row["latest"], row["content_changed"]) for row in history.json()
    ] == [(latest, True, True), (pinned, False, False), (original, False, True)]

    compare = client.get("/api/artifacts/compare", params={"base": pinned, "head": latest})
    assert compare.status_code == 200, compare.text
    comparison = compare.json()
    assert comparison["base"]["id"] == pinned
    assert comparison["head"]["id"] == latest
    assert (comparison["added"], comparison["removed"]) == (1, 1)


def test_cli_publication_pin_and_dashboard_survive_transfer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("CANON_STORE", "ORCHESTRA_STORE", "CANON_READONLY"):
        monkeypatch.delenv(name, raising=False)
    source = tmp_path / "source"
    target = tmp_path / "target"
    _init_checkout(source)
    _init_checkout(target)
    _create(
        source,
        "--type",
        "score:effort",
        "--subject",
        EFFORT,
        "--payload",
        json.dumps({"goal": "Browse approved artifacts", "kind": "deliver"}),
    )
    _create(
        source,
        "--type",
        "score:phase",
        "--subject",
        PHASE,
        "--payload",
        json.dumps({"title": "Layout", "ordinal": 1, "effort": EFFORT}),
        "--body",
        "## Problem\n\nReview layout.\n\n## Approach\n\nPin it.\n\n"
        "## Exit criteria\n\nServe approved bytes.\n",
    )

    note = tmp_path / f"{SUBJECT}.md"
    note.write_bytes(TEXT)
    published = _publish(source, SUBJECT, note)
    original = _record_id(published)
    assert published["digest"] == content_digest(TEXT)
    pinned = _record_id(_associate(source, original))

    body = tmp_path / "contract.md"
    body.write_text(BLUEPRINT_BODY, encoding="utf-8")
    digest = _orchestra_ok(source, "blueprint-hash", str(body), "--artifact-id", pinned).strip()
    _create(
        source,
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
                "artifact_pins": [pinned],
                "template_version": 1,
                "contract_sha256": digest,
            }
        ),
        "--body-file",
        str(body),
    )

    note.write_bytes(REVISED_TEXT)
    latest = _record_id(_publish(source, SUBJECT, note, "--supersede", pinned))
    with TestClient(create_app(Workspace.resolve(source, access=Access.READ).open())) as client:
        _browse(client, original, pinned, latest)

    archive = tmp_path / "transfer.jsonl"
    exported = _canon(source, "export", "--out", str(archive))
    assert exported.returncode == 0, exported.stderr
    imported = _canon(target, "import", str(archive))
    assert imported.returncode == 0, imported.stderr

    project = Workspace.resolve(target, access=Access.READ).open()
    with TestClient(create_app(project)) as client:
        _browse(client, original, pinned, latest)
        with closing(sqlite3.connect(project.store_path / "canon.db")) as db, db:
            db.execute(
                "UPDATE content SET data = ? WHERE digest = ?",
                (b"corrupt approved content", content_digest(TEXT)),
            )
        response = client.get("/api/artifacts/content", params={"revision": pinned})
        assert response.status_code == 500
        assert pinned in response.json()["error"]
        assert REVISED_TEXT not in response.content

        response = client.get("/api/artifacts/content", params={"revision": latest})
        assert response.status_code == 200
        assert response.content == REVISED_TEXT
