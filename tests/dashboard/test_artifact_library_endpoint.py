from __future__ import annotations

import sqlite3
from contextlib import closing
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from canon_support import create, make_project
from fastapi.responses import PlainTextResponse
from fastapi.testclient import TestClient
from PIL import Image
from test_artifact_library import EFFORT, _edit_payload, _idea, _plan, _publish

from dashboard.backend.server.app import DashboardApp, create_app
from dashboard.backend.server.service import Reader
from orchestra.canon.content import content_digest
from orchestra.canon.project import Project
from orchestra.score.planning.artifact_records import associate, export
from orchestra.views.read.artifacts import RevisionContent


@pytest.fixture
def project(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "repo")
    create(project, "score:effort", EFFORT, {"goal": "Ship", "kind": "deliver"})
    return project


@pytest.fixture
def client(project: Project) -> TestClient:
    return TestClient(create_app(project))


def _sandboxed(response: httpx.Response) -> None:
    assert response.headers["Content-Security-Policy"] == (
        "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline'; "
        "style-src 'unsafe-inline'; img-src data:; media-src data:"
    )
    assert response.headers["X-Content-Type-Options"] == "nosniff"


def _error(response: httpx.Response, status: int, *names: str) -> None:
    assert response.status_code == status
    assert all(name in response.json()["error"] for name in names)


def test_library_and_history_refresh(project: Project, client: TestClient) -> None:
    first = _publish(project, "page", "page.md", b"old", effort=EFFORT)
    _publish(project, "other", "other.md", b"other")
    initial = client.get("/api/artifacts")
    assert initial.status_code == 200
    assert {row["subject"] for row in initial.json()} == {"other", "page"}

    _idea(project, "review")
    linked = associate(project, first, idea="review")["id"]
    _plan(project, "p1", [first], {first: b"old"})
    latest = _publish(project, "page", "page.md", b"new", supersedes=linked)
    pin = {"phase": "p1", "effort": EFFORT, "revisions": [first]}

    response = client.get("/api/artifacts")
    assert response.status_code == 200
    entries = response.json()
    times = [entry["latest"]["recorded_at"] for entry in entries]
    assert times == sorted(times, reverse=True)
    by_subject = {entry["subject"]: entry for entry in entries}
    assert len(entries) == len(by_subject) == 2
    page = by_subject["page"]
    assert page["latest"]["id"] == latest
    assert page["latest"]["digest"] == content_digest(b"new")
    assert page["revision_count"] == 3
    assert page["ideas"] == ["review"]
    assert page["efforts"] == [EFFORT]
    assert page["pinned_by"] == [pin]

    path = "/api/artifacts/history"
    response = client.get(path, params={"subject": "page"})
    assert response.status_code == 200
    rows = response.json()
    assert [(row["ordinal"], row["summary"]["id"]) for row in rows] == [
        (3, latest),
        (2, linked),
        (1, first),
    ]
    assert [row["latest"] for row in rows] == [True, False, False]
    assert [row["content_changed"] for row in rows] == [True, False, True]
    assert rows[-1]["pinned_by"] == [pin]
    assert rows[1]["ideas"] == ["review"]
    _error(client.get(path, params={"subject": "unknown"}), 404, "unknown")


@pytest.mark.parametrize(("field", "value"), [("format", "pdf"), ("digest", None)])
def test_library_rejects_corrupt_superseded_revisions(
    project: Project, client: TestClient, field: str, value: str | None
) -> None:
    first = _publish(project, "page", "page.md", b"old")
    _publish(project, "page", "page.md", b"new", supersedes=first)
    _edit_payload(project, first, field, value)
    _error(client.get("/api/artifacts"), 500, first)


def test_library_rejects_dangling_pin(project: Project, client: TestClient) -> None:
    pin = _publish(project, "page", "page.md", b"old")
    _plan(project, "p1", [pin], {pin: b"old"})
    with closing(sqlite3.connect(project.store_path / "canon.db")) as db, db:
        db.execute("DELETE FROM records WHERE record_id = ?", (pin,))
    _error(client.get("/api/artifacts"), 500, pin)


def test_content_matches_export(project: Project, client: TestClient) -> None:
    first = _publish(project, "page", "page.html", b"<p>old</p>\r\n")
    second = _publish(project, "page", "page.html", b"<p>new</p>", supersedes=first)
    for revision in (first, second):
        response = client.get("/api/artifacts/content", params={"revision": revision})
        assert response.status_code == 200
        assert response.content == export(project, revision, by_id=True)
        assert response.headers["Content-Type"] == "text/html; charset=utf-8"
        _sandboxed(response)


@pytest.mark.parametrize("damage", ["missing", "digest", "byte_count"])
def test_content_errors_name_the_revision(
    project: Project, client: TestClient, damage: str
) -> None:
    data = b"artifact bytes"
    revision = _publish(project, "page", "page.html", data)
    digest = content_digest(data)
    if damage == "byte_count":
        _edit_payload(project, revision, "byte_count", len(data) + 1)
    else:
        with closing(sqlite3.connect(project.store_path / "canon.db")) as db, db:
            if damage == "missing":
                db.execute("DELETE FROM content WHERE digest = ?", (digest,))
            else:
                db.execute("UPDATE content SET data = ? WHERE digest = ?", (b"other bytes", digest))
    response = client.get("/api/artifacts/content", params={"revision": revision})
    _error(response, 500, revision)
    assert data not in response.content
    _sandboxed(response)


def test_content_sandboxes_not_found_and_query_errors(client: TestClient) -> None:
    path = "/api/artifacts/content"
    response = client.get(path, params={"revision": "rec-missing"})
    _error(response, 404, "rec-missing")
    _sandboxed(response)
    response = client.get(path)
    assert response.status_code == 422
    _sandboxed(response)


def test_compare_text_and_identical_revisions(project: Project, client: TestClient) -> None:
    base = _publish(project, "page", "page.md", b"keep\r\nold\n")
    head = _publish(project, "page", "page.md", b"keep\r\nnew", supersedes=base)
    path = "/api/artifacts/compare"
    response = client.get(path, params={"base": base, "head": head})
    assert response.status_code == 200
    result = response.json()
    assert (result["mode"], result["identical"], result["added"], result["removed"]) == (
        "text",
        False,
        1,
        1,
    )
    assert result["hunks"] == [
        {
            "base_start": 1,
            "base_count": 2,
            "head_start": 1,
            "head_count": 2,
            "lines": [
                {"kind": "context", "text": "keep\r\n"},
                {"kind": "remove", "text": "old\n"},
                {"kind": "add", "text": "new"},
            ],
        }
    ]
    _idea(project, "review")
    linked = associate(project, head, idea="review")["id"]
    response = client.get(path, params={"base": head, "head": linked})
    assert response.status_code == 200
    result = response.json()
    assert result["identical"] is True
    assert result["hunks"] == []
    assert (result["added"], result["removed"]) == (0, 0)


def _png(color: str) -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (2, 2), color).save(buffer, "PNG")
    return buffer.getvalue()


def test_compare_raster_revisions_is_visual(project: Project, client: TestClient) -> None:
    base = _publish(project, "shot", "shot.png", _png("red"))
    head = _publish(project, "shot", "shot.png", _png("blue"), supersedes=base)
    response = client.get("/api/artifacts/compare", params={"base": base, "head": head})
    assert response.status_code == 200
    result = response.json()
    assert (result["mode"], result["identical"], result["hunks"]) == ("visual", False, [])


def test_compare_errors_name_subjects_and_revisions(project: Project, client: TestClient) -> None:
    base = _publish(project, "left", "page.txt", b"old")
    other = _publish(project, "right", "page.txt", b"other")
    head = _publish(project, "left", "page.txt", b"new", supersedes=base)
    path = "/api/artifacts/compare"
    _error(client.get(path, params={"base": base, "head": other}), 400, "left", "right")
    _error(client.get(path, params={"base": base, "head": "rec-missing"}), 404, "rec-missing")

    invalid = b"\xff\xfe"
    digest = content_digest(invalid)
    with closing(sqlite3.connect(project.store_path / "canon.db")) as db, db:
        db.execute("INSERT INTO content VALUES (?, ?)", (digest, invalid))
    _edit_payload(project, head, "digest", digest)
    _edit_payload(project, head, "byte_count", len(invalid))
    _error(client.get(path, params={"base": base, "head": head}), 500, head)
    _error(client.get(path, params={"base": head, "head": head}), 500, head)


def test_content_sandboxes_unhandled_errors(
    project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_reader: Reader, _revision: str) -> RevisionContent:
        raise RuntimeError("unexpected read failure")

    monkeypatch.setattr(Reader, "artifact_content", fail)
    client = TestClient(create_app(project), raise_server_exceptions=False)
    response = client.get("/api/artifacts/content", params={"revision": "rec-1"})
    assert response.status_code == 500
    _sandboxed(response)


@pytest.mark.parametrize(
    ("old", "new", "base_range", "head_range"),
    [
        (b"", b"line", (0, 0), (1, 1)),
        (b"line", b"", (1, 1), (0, 0)),
    ],
)
def test_compare_empty_revision(
    project: Project,
    client: TestClient,
    old: bytes,
    new: bytes,
    base_range: tuple[int, int],
    head_range: tuple[int, int],
) -> None:
    base = _publish(project, "page", "page.txt", old)
    head = _publish(project, "page", "page.txt", new, supersedes=base)
    response = client.get("/api/artifacts/compare", params={"base": base, "head": head})
    assert response.status_code == 200
    (hunk,) = response.json()["hunks"]
    assert (hunk["base_start"], hunk["base_count"]) == base_range
    assert (hunk["head_start"], hunk["head_count"]) == head_range


@pytest.mark.parametrize("path", ["/", "/index.html", "/api/artifacts"])
def test_dashboard_responses_forbid_inline_script(client: TestClient, path: str) -> None:
    policy = client.get(path).headers["Content-Security-Policy"]
    directives = dict(part.strip().split(" ", 1) for part in policy.split(";"))
    assert directives == {
        "default-src": "'self'",
        "script-src": "'self'",
        "style-src": "'self' 'unsafe-inline'",
        "img-src": "'self' data: blob:",
        "font-src": "'self' data:",
        "connect-src": "'self'",
        "frame-src": "'self'",
        "object-src": "'none'",
        "base-uri": "'none'",
        "form-action": "'self'",
        "frame-ancestors": "'self'",
    }


def test_artifact_content_keeps_only_the_sandbox_policy(
    project: Project, client: TestClient
) -> None:
    revision = _publish(project, "page", "page.html", b"<p>hi</p>")
    response = client.get("/api/artifacts/content", params={"revision": revision})
    assert response.status_code == 200
    _sandboxed(response)


def test_a_route_policy_is_not_replaced() -> None:
    app = DashboardApp()

    @app.get("/own")
    def own() -> PlainTextResponse:
        return PlainTextResponse("x", headers={"Content-Security-Policy": "sandbox"})

    assert TestClient(app).get("/own").headers["Content-Security-Policy"] == "sandbox"


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/docs/oauth2-redirect"])
def test_api_documentation_pages_keep_their_cdn_scripts(client: TestClient, path: str) -> None:
    response = client.get(path)
    assert response.status_code == 200
    assert "Content-Security-Policy" not in response.headers
