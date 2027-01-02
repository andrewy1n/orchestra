from __future__ import annotations

import json
import shutil
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from conftest import git
from fastapi.testclient import TestClient
from PIL import Image

from dashboard.backend import review
from dashboard.backend.server.app import create_app
from dashboard.backend.server.pull_requests import PhaseReviewCache
from orchestra.canon.project import Project
from orchestra.canon.sections import body_sections
from orchestra.canon.types import JsonObject
from orchestra.conductor.agents.telemetry import phase_deliver_dir
from orchestra.conductor.landing.landing import landing_payload
from orchestra.conductor.landing.merge_evidence import (
    CheckEvidence,
    EvidenceSnapshot,
    RequiredCheck,
)
from orchestra.conductor.landing.merge_request import write_merge_request
from orchestra.conductor.verification.review.reviewer import (
    build_review_check_run_payload,
    render_reviewer_output,
)
from orchestra.score.planning.blueprint import compute_contract_sha256
from orchestra.tools import Git, ToolError
from tests.dashboard import test_blueprint_read_models
from tests.dashboard.test_blueprint_read_models import (
    CONTRACT,
    EFFORT,
    PHASE,
    _blueprint,
    _phase,
    _worktree,
    create,
)

review_project = test_blueprint_read_models.project

PARAMS = {"effort": EFFORT, "phase": PHASE}
PR_URL = "https://github.com/example/project/pull/5"


@pytest.fixture
def planned(review_project: Project) -> Project:
    _phase(review_project)
    _blueprint(review_project)
    return review_project


def _media(project: Project, head: str, *, video: bool = True) -> Path:
    directory = phase_deliver_dir(project.project_root, PHASE) / "visual" / head
    directory.mkdir(parents=True)
    manifest: dict[str, object] = {
        "revision": head,
        "files": ["after.webp"] + (["walkthrough.webm"] if video else []),
        "screens": [
            {
                "name": "work",
                "state": "new",
                "images": {
                    "wide": {"before": None, "after": "after.webp"},
                },
            }
        ],
    }
    if video:
        manifest["video"] = "walkthrough.webm"
        manifest["chapters"] = [{"screen": "work", "start": 0}]
        (directory / "walkthrough.webm").write_bytes(b"0123456789")
    (directory / "manifest.json").write_text(json.dumps(manifest))
    (directory / "after.webp").write_bytes(b"image")
    (directory / "unlisted.webp").write_bytes(b"private")
    return directory


def _tour(
    project: Project, head: str, *, sentence: str = "The review leads with the tour."
) -> Path:
    directory = phase_deliver_dir(project.project_root, PHASE) / "tour" / head
    directory.mkdir(parents=True)
    (directory / "tour.ts").write_text("// tour\n", encoding="utf-8")
    (directory / "scenario.webm").write_bytes(b"0123456789")
    images: list[dict[str, object]] = []
    for width in (390, 1280):
        before = f"scenario-review-{width}-before.png"
        after = f"scenario-review-{width}.png"
        Image.new("RGB", (width, 1), "blue").save(directory / before)
        Image.new("RGB", (width, 1), "red").save(directory / after)
        images.append({"name": "review", "width": width, "before": before, "after": after})
    manifest = {
        "revision": head,
        "base": "b" * 40,
        "digest": "sha256:tour",
        "script": "tour.ts",
        "scenarios": [
            {
                "id": "scenario",
                "sentence": sentence,
                "new": False,
                "result": "passed",
                "error": None,
                "screenshot": None,
                "clip": "scenario.webm",
                "before_error": None,
                "images": images,
            }
        ],
    }
    (directory / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return directory


def test_review_without_a_pull_request(planned: Project) -> None:
    client = TestClient(create_app(planned))
    response = client.get("/api/phase/review", params=PARAMS)
    assert response.status_code == 200, response.text
    assert response.json()["github_state"] == "no-pull-request"
    assert response.json()["review_state"] == "no-review"
    assert response.json()["media_state"] == "no-ui-change"
    assert response.json()["tour_state"] == "no-tour"
    assert response.json()["tour"] is None
    assert response.json()["request_state"] == "none"
    assert response.json()["merge_action"] is None


def test_review_returns_a_typed_verdict_and_findings(planned: Project) -> None:
    head = Git(_worktree(planned)).head()
    payload = build_review_check_run_payload(
        criterion_id="review", phase_head=head, effort=EFFORT, phase=PHASE, verdict="PASS"
    )
    planned.create(
        record_type="tuner:check-run",
        subject=f"{PHASE}-review",
        payload={
            "criterion_id": payload["criterion_id"],
            "revision": payload["revision"],
            "result": payload["result"],
            "effort": payload["effort"],
            "phase": payload["phase"],
            "method": payload["method"],
            "signed_by": payload["signed_by"],
            "evidence_kind": payload["evidence_kind"],
        },
        body=render_reviewer_output(
            {
                "verdict": "PASS",
                "findings": [
                    {
                        "task": "p1",
                        "kind": "advisory",
                        "expected": "Compact display",
                        "observed": "The mobile page is longer",
                        "severity": "minor",
                        "blocking": False,
                        "locations": ["ui.svelte:5"],
                    }
                ],
                "integration": {
                    "interfaces": "",
                    "assumptions": "",
                    "invariants": "",
                    "conflicts": "",
                },
                "demoted": [],
            }
        ),
    )
    response = TestClient(create_app(planned)).get("/api/phase/review", params=PARAMS)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["review_state"] == "available"
    assert data["review"]["verdict"] == "PASS"
    assert data["review"]["head"] == head
    assert data["review"]["findings"][0]["locations"] == ["ui.svelte:5"]


def test_review_media_scope_and_ranges(planned: Project) -> None:
    head = Git(_worktree(planned)).head()
    directory = _media(planned, head)
    client = TestClient(create_app(planned))
    url = "/api/phase/review/media"
    params = {**PARAMS, "revision": head}
    response = client.get(
        url, params={**params, "file": "walkthrough.webm"}, headers={"Range": "bytes=2-5"}
    )
    assert response.status_code == 206, response.text
    assert response.headers["content-range"] == "bytes 2-5/10"
    assert response.headers["content-type"] == "video/webm"
    assert response.content == b"2345"
    assert (
        client.get(url, params={**params, "file": "after.webp"}).headers["content-type"]
        == "image/webp"
    )
    assert client.get(url, params={**params, "file": "unlisted.webp"}).status_code == 404
    assert client.get(url, params={**params, "file": "../after.webp"}).status_code == 404
    (directory / "after.webp").unlink()
    (directory / "after.webp").symlink_to(directory / "unlisted.webp")
    assert client.get(url, params={**params, "file": "after.webp"}).status_code == 404


def test_review_returns_tour_state_and_serves_only_named_tour_files(planned: Project) -> None:
    head = Git(_worktree(planned)).head()
    directory = _tour(planned, head)
    (directory / "unlisted.png").write_bytes(b"private")
    client = TestClient(create_app(planned))

    response = client.get("/api/phase/review", params=PARAMS)

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["tour_state"] == "available"
    assert data["tour"]["revision"] == head
    assert data["tour"]["scenarios"][0]["sentence"] == "The review leads with the tour."
    assert data["tour"]["scenarios"][0]["clip"] == "scenario.webm"
    assert data["tour"]["scenarios"][0]["images"][0]["after"] == "scenario-review-390.png"
    url = "/api/phase/review/media"
    params = {**PARAMS, "revision": head}
    clip = client.get(url, params={**params, "file": "scenario.webm"})
    assert clip.status_code == 200, clip.text
    assert clip.headers["content-type"] == "video/webm"
    assert clip.content == b"0123456789"
    image = client.get(url, params={**params, "file": "scenario-review-390.png"})
    assert image.status_code == 200, image.text
    assert image.headers["content-type"] == "image/png"
    assert client.get(url, params={**params, "file": "unlisted.png"}).status_code == 404
    assert client.get(url, params={**params, "file": "../scenario.webm"}).status_code == 404


def test_review_marks_a_corrupt_tour_manifest_unavailable(planned: Project) -> None:
    head = Git(_worktree(planned)).head()
    directory = phase_deliver_dir(planned.project_root, PHASE) / "tour" / head
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text("{", encoding="utf-8")

    response = TestClient(create_app(planned)).get("/api/phase/review", params=PARAMS)

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["tour_state"] == "unavailable"
    assert data["tour"] is None
    assert data["github_state"] == "no-pull-request"
    assert data["review_state"] == "no-review"


def test_review_media_capture_without_a_video_serves_the_screens(planned: Project) -> None:
    head = Git(_worktree(planned)).head()
    _media(planned, head, video=False)
    client = TestClient(create_app(planned))

    response = client.get("/api/phase/review", params=PARAMS)

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["media_state"] == "available"
    assert data["media"]["video"] is None
    assert data["media"]["chapters"] == []
    image = client.get(
        "/api/phase/review/media", params={**PARAMS, "revision": head, "file": "after.webp"}
    )
    assert image.status_code == 200, image.text
    missing = client.get(
        "/api/phase/review/media",
        params={**PARAMS, "revision": head, "file": "walkthrough.webm"},
    )
    assert missing.status_code == 404


def test_review_refreshes_pending_checks_and_drops_unavailable_answers(
    review_project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    planned = review_project
    _phase(planned)
    create(
        planned,
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "general",
            "requirements": ["R1", "R2"],
            "artifacts": [],
            "protected_paths": [],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(body_sections(CONTRACT)["Contract"]),
        },
        CONTRACT,
    )
    head = Git(_worktree(planned)).head()
    base = planned.project_root
    with (base / "orchestra.toml").open("a") as config:
        config.write(
            '\n[land]\nadapter = "github-pr"\n[merge_evidence]\nadapter = "github-actions"\n'
        )
    planned.create(
        record_type="conductor:landing",
        subject=PHASE,
        payload=landing_payload(PHASE, 5, PR_URL, head, "pending", EFFORT),
    )
    _media(planned, head)
    write_merge_request(phase_deliver_dir(base, PHASE), head)
    check = RequiredCheck("test")
    pending = CheckEvidence(check, "pending", head, PR_URL, datetime(2026, 12, 24, tzinfo=UTC))
    monkeypatch.setattr(
        review,
        "collect_evidence",
        lambda *_, **__: EvidenceSnapshot(head, (check,), (pending,)),
    )
    now = 1.0
    work: list[Callable[[], None]] = []
    cache = PhaseReviewCache[review.GitHubReview](clock=lambda: now, start=work.append)
    monkeypatch.setattr("dashboard.backend.server.service.PhaseReviewCache", lambda: cache)
    offline = False

    def github(_client: review._ReviewGitHub, *_args: str) -> JsonObject:
        if offline:
            raise ToolError("GitHub offline", [], None, "")
        return {
            "number": 5,
            "url": PR_URL,
            "title": "Review this",
            "additions": 7,
            "deletions": 2,
            "body": "",
            "state": "OPEN",
            "isDraft": False,
            "headRefName": "phase/p1",
            "headRefOid": head,
            "baseRefOid": head,
            "baseRefName": "main",
            "mergeable": "MERGEABLE",
            "isCrossRepository": False,
            "mergeCommit": None,
            "createdAt": "2026-12-24T00:00:00Z",
            "updatedAt": "2026-12-24T00:00:00Z",
            "mergedAt": None,
            "closedAt": None,
            "files": [{"path": "tests/test_phase.py", "additions": 7, "deletions": 2}],
            "changedFiles": 1,
        }

    monkeypatch.setattr(review._ReviewGitHub, "_json", github)
    client = TestClient(create_app(planned))
    url = "/api/phase/review"
    loading = client.get(url, params=PARAMS)
    assert loading.status_code == 200, loading.text
    assert loading.json()["github_state"] == "loading"
    assert len(work) == 1
    work.pop()()
    response = client.get(url, params=PARAMS)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["github_state"] == "available"
    assert data["pull_request"]["title"] == "Review this"
    assert data["diff"] == [{"group": "tests", "files": 1, "additions": 7, "deletions": 2}]
    assert data["checks"][0]["state"] == "pending"
    assert data["checks"][0]["duration_seconds"] >= 0
    assert data["request_state"] == "requested"
    assert data["media_state"] == "available"
    before = client.get("/api/token").json()["token"]
    now += 30
    assert client.get(url, params=PARAMS).json()["github_state"] == "unavailable"
    offline = True
    work.pop()()
    response = client.get(url, params=PARAMS)
    assert response.json()["github_state"] == "unavailable"
    assert response.json()["github_error"] == "GitHub offline"
    assert response.json()["pull_request"] is None
    assert response.json()["merge_action"] is None
    assert client.get("/api/token").json()["token"] != before


def _git(root: Path, *args: str) -> str:
    result = git(root, *args)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_review_blocks_without_fetching_a_github_base_missing_locally(
    review_project: Project,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    planned = review_project
    _phase(planned)
    create(
        planned,
        "score:blueprint",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "domain": "general",
            "requirements": ["R1", "R2"],
            "artifacts": [],
            "protected_paths": [],
            "template_version": 1,
            "contract_sha256": compute_contract_sha256(body_sections(CONTRACT)["Contract"]),
        },
        CONTRACT,
    )
    root = planned.project_root
    worktree = _worktree(planned)
    head = Git(worktree).head()
    other = tmp_path / "other"
    _git(tmp_path, "clone", str(root), str(other))
    _git(other, "config", "user.email", "test@example.com")
    _git(other, "config", "user.name", "test")
    (other / "later.txt").write_text("later\n", encoding="utf-8")
    _git(other, "add", "later.txt")
    _git(other, "commit", "-qm", "later")
    moved = _git(other, "rev-parse", "HEAD")
    assert Git(worktree).resolve(moved) is None
    planned.create(
        record_type="conductor:landing",
        subject=PHASE,
        payload=landing_payload(PHASE, 5, PR_URL, head, "pending", EFFORT),
    )
    work: list[Callable[[], None]] = []
    cache = PhaseReviewCache[review.GitHubReview](start=work.append)
    monkeypatch.setattr("dashboard.backend.server.service.PhaseReviewCache", lambda: cache)

    def github(_client: review._ReviewGitHub, *_args: str) -> JsonObject:
        return {
            "number": 5,
            "url": PR_URL,
            "title": "Review this",
            "additions": 7,
            "deletions": 2,
            "body": "",
            "state": "OPEN",
            "isDraft": False,
            "headRefName": "phase/p1",
            "headRefOid": head,
            "baseRefOid": moved,
            "baseRefName": "main",
            "mergeable": "MERGEABLE",
            "isCrossRepository": False,
            "mergeCommit": None,
            "createdAt": "2026-12-24T00:00:00Z",
            "updatedAt": "2026-12-24T00:00:00Z",
            "mergedAt": None,
            "closedAt": None,
            "files": [{"path": "tests/test_phase.py", "additions": 7, "deletions": 2}],
            "changedFiles": 1,
        }

    monkeypatch.setattr(review._ReviewGitHub, "_json", github)
    client = TestClient(create_app(planned))
    loading = client.get("/api/phase/review", params=PARAMS)
    assert loading.status_code == 200, loading.text
    assert loading.json()["github_state"] == "loading"
    work.pop()()
    response = client.get("/api/phase/review", params=PARAMS)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["github_state"] == "available"
    assert data["merge_decision"]["head"] == head
    assert data["merge_decision"]["decision"] == "blocked"
    assert [reason["kind"] for reason in data["merge_decision"]["reasons"]] == ["phase-gate"]
    assert "not in the local repository" in data["merge_decision"]["reasons"][0]["detail"]
    assert data["merge_decision"]["mergeability_checked"] is False
    assert data["merge_action"] is None
    assert Git(worktree).resolve(moved) is None


@pytest.mark.parametrize(
    ("branch", "base_land", "head_land", "decision", "kinds"),
    [
        ("main", 'merge = "human"', 'merge = "auto"', "wait-for-human", {"human-policy"}),
        (
            "milestone/launch",
            'merge = "human"\nmilestone = "human"',
            'merge = "auto"\nmilestone = "auto"',
            "wait-for-human",
            {"human-policy"},
        ),
        ("milestone/launch", 'milestone = "auto"', 'milestone = "human"', "merge", set()),
        ("main", 'milestone = "auto"', 'milestone = "auto"', "wait-for-human", {"human-policy"}),
    ],
)
def test_review_decides_with_the_policy_of_the_base_commit(
    review_project: Project,
    monkeypatch: pytest.MonkeyPatch,
    branch: str,
    base_land: str,
    head_land: str,
    decision: str,
    kinds: set[str],
) -> None:
    planned = review_project
    _phase(planned)
    _blueprint(planned)
    root = planned.project_root
    worktree = _worktree(planned)
    policy = (root / "orchestra.toml").read_text(encoding="utf-8")
    land = '[land]\nadapter = "github-pr"\n{}\n[merge_evidence]\nadapter = "github-actions"\n'
    (worktree / "orchestra.toml").write_text(policy + land.format(head_land), encoding="utf-8")
    _git(worktree, "commit", "-qam", "phase policy")
    head = Git(worktree).head()
    (root / "orchestra.toml").write_text(policy + land.format(base_land), encoding="utf-8")
    _git(root, "commit", "-qam", "base policy")
    base = _git(root, "rev-parse", "HEAD")
    planned.create(
        record_type="conductor:landing",
        subject=PHASE,
        payload=landing_payload(PHASE, 5, PR_URL, head, "pending", EFFORT),
    )
    check = RequiredCheck("test")
    passed = CheckEvidence(check, "pass", head, PR_URL, datetime(2026, 12, 24, tzinfo=UTC))
    monkeypatch.setattr(
        review, "collect_evidence", lambda *_, **__: EvidenceSnapshot(head, (check,), (passed,))
    )
    monkeypatch.setattr(review.gate, "gate_terms", lambda *_, **__: [])
    monkeypatch.setattr(review.land, "detect_contract_deviations", lambda *_, **__: [])
    work: list[Callable[[], None]] = []
    cache = PhaseReviewCache[review.GitHubReview](start=work.append)
    monkeypatch.setattr("dashboard.backend.server.service.PhaseReviewCache", lambda: cache)

    def github(_client: review._ReviewGitHub, *_args: str) -> JsonObject:
        return {
            "number": 5,
            "url": PR_URL,
            "title": "Review this",
            "additions": 7,
            "deletions": 2,
            "body": "",
            "state": "OPEN",
            "isDraft": False,
            "headRefName": "phase/p1",
            "headRefOid": head,
            "baseRefOid": base,
            "baseRefName": branch,
            "mergeable": "MERGEABLE",
            "isCrossRepository": False,
            "mergeCommit": None,
            "createdAt": "2026-12-24T00:00:00Z",
            "updatedAt": "2026-12-24T00:00:00Z",
            "mergedAt": None,
            "closedAt": None,
            "files": [{"path": "tests/test_phase.py", "additions": 7, "deletions": 2}],
            "changedFiles": 1,
        }

    monkeypatch.setattr(review._ReviewGitHub, "_json", github)
    client = TestClient(create_app(planned))
    assert client.get("/api/phase/review", params=PARAMS).json()["github_state"] == "loading"
    work.pop()()
    data = client.get("/api/phase/review", params=PARAMS).json()
    assert data["merge_decision"]["decision"] == decision
    assert {reason["kind"] for reason in data["merge_decision"]["reasons"]} == kinds
    assert data["merge_decision"]["mergeability_checked"] is True


def _demo_manifest(head: str) -> dict[str, object]:
    return {
        "revision": head,
        "base": head,
        "digest": "sha256:demo",
        "probe": "review",
        "scenarios": [
            {
                "id": "review-tab",
                "title": "Open review",
                "short": "Review",
                "trigger": "GET /api/phase/review",
                "summary_before": "No demos",
                "summary_after": "Typed demos",
                "changed": True,
                "kind": "text",
                "before": "before",
                "after": "after",
                "files": ["dashboard/backend/review.py"],
            }
        ],
    }


def test_review_includes_structured_proof_and_demos(planned: Project) -> None:
    head = Git(_worktree(planned)).head()
    directory = phase_deliver_dir(planned.project_root, PHASE) / "demo" / head
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text(json.dumps(_demo_manifest(head)), encoding="utf-8")

    response = TestClient(create_app(planned)).get("/api/phase/review", params=PARAMS)

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["github_state"] == "no-pull-request"
    assert data["attention"] == [] or isinstance(data["attention"], list)
    assert isinstance(data["change_map"], list)
    assert data["audit"] is not None
    assert data["audit"]["head"] == head
    assert data["demo_state"] == "available"
    assert data["demos"]["revision"] == head
    assert data["demos"]["scenarios"][0]["kind"] == "text"

    shutil.rmtree(_worktree(planned))
    missing = TestClient(create_app(planned)).get("/api/phase/review", params=PARAMS)
    assert missing.status_code == 200, missing.text
    body = missing.json()
    assert body["audit"] is not None
    assert isinstance(body["attention"], list)
    assert isinstance(body["change_map"], list)


def test_review_names_the_cause_when_the_proof_summary_fails(
    planned: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object, **__: object) -> None:
        raise ValueError("receipt is malformed")

    monkeypatch.setattr("dashboard.backend.review.proof_summary", fail)

    response = TestClient(create_app(planned)).get("/api/phase/review", params=PARAMS)

    assert response.status_code == 200, response.text
    assert [item["summary"] for item in response.json()["attention"]] == [
        "Proof summary unavailable: receipt is malformed"
    ]


def test_review_marks_corrupt_demo_manifest_unavailable(planned: Project) -> None:
    head = Git(_worktree(planned)).head()
    directory = phase_deliver_dir(planned.project_root, PHASE) / "demo" / head
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text("{", encoding="utf-8")

    response = TestClient(create_app(planned)).get("/api/phase/review", params=PARAMS)

    assert response.status_code == 200, response.text
    data = response.json()
    assert data["demo_state"] == "unavailable"
    assert data["demos"] is None
    assert data["github_state"] == "no-pull-request"


def test_review_defaults_structured_fields_without_a_demo(planned: Project) -> None:
    response = TestClient(create_app(planned)).get("/api/phase/review", params=PARAMS)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["attention"] == [] or isinstance(data["attention"], list)
    assert isinstance(data["change_map"], list)
    assert "audit" in data
    assert data["demo_state"] == "no-demo"
    assert data["demos"] is None
