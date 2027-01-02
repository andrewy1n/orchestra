"""Publish the visual report, look it up, and link it from the pull request."""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from conductor_support import PHASE, Cli, Phase, _packet, _review_repo_head, seed
from conftest import git
from PIL import Image

from orchestra.canon.payload_view import payload_field
from orchestra.canon.project import open_store
from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents.telemetry import phase_deliver_dir
from orchestra.conductor.landing import land
from orchestra.conductor.landing.tour_media import read_tour_media
from orchestra.conductor.landing.visual_report import (
    find_visual_report,
    publish_visual_report,
    report_subject,
    report_title,
)
from orchestra.conductor.verification.review.visual_evidence import (
    VisualEvidenceError,
    read_visual_evidence,
    record_reviewed_images,
    visual_digest,
)
from orchestra.config.project_config import load_project_config
from orchestra.score.planning.artifact_records import export, history
from orchestra.tools import Git
from orchestra.tools.github import GitHubCheck

URL = "https://github.com/owner/repo/pull/7"
VISUAL = """
[land]
adapter = "github-pr"
merge = "human"

[checks.capture]
kind = "dynamic"
command = "false"

[review.visual]
check = "capture"
output_dir = ".suite/capture"
dashboard_url = "http://localhost:8765"
"""


@dataclass
class FakeGh:
    head: str = ""
    created: list[tuple[str, str]] = field(default_factory=lambda: [])

    def push_branch(self, remote: str, branch: str) -> None:
        del remote, branch

    def find_pull_request(self, head: str) -> tuple[int, str] | None:
        del head
        return None

    def create_pull_request(
        self, head: str, base: str, title: str, body: str, *, draft: bool = False
    ) -> tuple[int, str]:
        del head, base, draft
        self.created.append((title, body))
        return 7, URL

    def update_pull_request(self, number: int, title: str, body: str) -> None:
        raise AssertionError("no pull request exists to update")

    def pull_request_is_draft(self, number: int) -> bool:
        del number
        return False

    def set_pull_request_draft(self, number: int, *, draft: bool) -> None:
        raise AssertionError("no pull request exists to change draft state")

    def head_sha(self, number: int) -> str:
        del number
        return self.head

    def checks(self, number: int) -> tuple[GitHubCheck, ...]:
        del number
        return (GitHubCheck("CI", "completed", "success"),)


def _write_capture(
    path: Path,
    revision: str,
    color: str = "red",
    *,
    screens: tuple[str, ...] = ("home",),
    video: bool = True,
) -> None:
    path.mkdir(parents=True)
    images: list[str] = []
    for screen in screens:
        for width in (390, 1280):
            name = f"{screen}-{width}.png"
            with Image.new("RGB", (width, 1), color) as image:
                image.save(path / name)
            images.append(name)
    manifest: dict[str, object] = {
        "revision": revision,
        "images": images,
    }
    if video:
        (path / "walkthrough.webm").write_bytes(b"webm-bytes")
        manifest["video"] = "walkthrough.webm"
        manifest["chapters"] = [
            {"screen": screen, "start": index * 2} for index, screen in enumerate(screens)
        ]
    (path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def _write_tour(
    log: Path, revision: str, *, sentence: str = "The review leads with the tour."
) -> None:
    directory = log / "tour" / revision
    directory.mkdir(parents=True)
    (directory / "tour.ts").write_text("// tour script\n", encoding="utf-8")
    (directory / "scenario.webm").write_bytes(b"tour-clip")
    images: list[dict[str, object]] = []
    for width in (390, 1280):
        before = f"scenario-review-{width}-before.png"
        after = f"scenario-review-{width}.png"
        with Image.new("RGB", (width, 1), "blue") as image:
            image.save(directory / before)
        with Image.new("RGB", (width, 1), "red") as image:
            image.save(directory / after)
        images.append({"name": "review", "width": width, "before": before, "after": after})
    manifest = {
        "revision": revision,
        "base": "b" * 40,
        "digest": f"tour-{revision}",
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


def _prepare(phase: Phase, scope: str = "**") -> str:
    git(phase.repo, "switch", "-qc", "visual")
    ignore = phase.repo / ".gitignore"
    existing = ignore.read_text(encoding="utf-8") if ignore.is_file() else ""
    ignore.write_text(existing + ".suite/\n", encoding="utf-8")
    with (phase.repo / "orchestra.toml").open("a", encoding="utf-8") as policy:
        policy.write(VISUAL.replace('command = "false"', f'command = "false"\nscope = ["{scope}"]'))
    git(phase.repo, "add", "orchestra.toml", ".gitignore")
    git(phase.repo, "commit", "-qm", "visual review")
    head = Git(phase.repo).head()
    _write_capture(phase.repo / ".suite/capture", head)
    _record_images(phase)
    return _review_repo_head(phase)


def _seed_base(phase: Phase, screens: tuple[str, ...]) -> Path:
    git = Git(phase.repo)
    base = git.merge_base("main", git.head())
    cache = phase_deliver_dir(phase.repo, PHASE) / "visual-base" / base
    _write_capture(cache, base, screens=screens)
    return cache


def _record_images(phase: Phase) -> None:
    log = phase_deliver_dir(phase.repo, PHASE)
    log.mkdir(parents=True, exist_ok=True)
    evidence = read_visual_evidence(phase.repo, load_project_config(phase.repo), "main", log)
    record_reviewed_images(log, Git(phase.repo).head(), visual_digest(evidence))


def _publish(phase: Phase, *, reviewed: str | None = None) -> str:
    project = open_store(phase.store)
    log = phase_deliver_dir(phase.repo, PHASE)
    record = publish_visual_report(project, phase.repo, PHASE, "main", log, reviewed=reviewed)
    assert record is not None
    return record["id"]


def _land(phase: Phase, gh: FakeGh, *, draft: bool = False) -> land.LandingResult:
    gh.head = Git(phase.repo).head()
    return land.land_phase(
        Workspace(phase.store),
        PHASE,
        phase.repo,
        gh,
        base="main",
        remote="origin",
        poll_interval_s=1,
        timeout_s=10,
        draft=draft,
        blocker_summary="blocked" if draft else "",
    )


@pytest.fixture
def phase(store: Path, cli: Cli) -> Phase:
    return seed(store, cli)


def test_publish_embeds_webp_and_webm_and_names_the_revision(phase: Phase) -> None:
    head = _prepare(phase)
    revision_id = _publish(phase)
    project = open_store(phase.store)
    report = find_visual_report(project, PHASE, head)
    assert report is not None
    assert report["id"] == revision_id
    title = payload_field(report, "title")
    assert title == report_title(PHASE, head)
    assert PHASE in str(title) and head in str(title)
    html = export(project, revision_id, by_id=True).decode()
    assert "data:image/webp;base64," in html
    assert "data:video/webm;base64," in html
    assert "merge-base capture unavailable" in html
    assert report_subject(PHASE) == report["subject"]
    media = phase_deliver_dir(phase.repo, PHASE) / "visual" / head
    assert (media / "manifest.json").is_file()
    assert (media / "walkthrough.webm").read_bytes() == b"webm-bytes"


def test_the_report_shows_a_removed_screen_with_its_before_image(phase: Phase) -> None:
    _prepare(phase)
    _seed_base(phase, ("home", "gone"))
    revision_id = _publish(phase)

    html = export(open_store(phase.store), revision_id, by_id=True).decode()

    removed, unchanged = html.split("<h1>Removed screens</h1>")[1].split(
        "<h1>Unchanged screens</h1>"
    )
    for width in (390, 1280):
        assert f'alt="Before gone-{width}.png" src="data:image/webp;base64,' in removed
    assert "The head capture has no such screen." in removed
    assert "home-390.png" in unchanged
    assert "No screens changed." not in html


def test_republish_reuses_the_revision_that_names_head(phase: Phase) -> None:
    head = _prepare(phase)
    first = _publish(phase)
    second = _publish(phase)
    assert first == second
    assert len(history(open_store(phase.store), report_subject(PHASE))) == 1
    assert find_visual_report(open_store(phase.store), PHASE, head) is not None


def test_ready_landing_links_the_exact_revision(phase: Phase) -> None:
    _prepare(phase)
    _packet(phase)
    revision_id = _publish(phase)
    gh = FakeGh()

    result = _land(phase, gh)

    assert result.result == "success"
    [(_title, body)] = gh.created
    assert "## Visual report" in body
    assert revision_id in body
    assert f"http://localhost:8765/#/artifacts/{report_subject(PHASE)}/{revision_id}" in body
    assert f"orchestra artifact export --id {revision_id}" in body


def test_draft_landing_links_the_exact_revision(phase: Phase) -> None:
    _prepare(phase)
    revision_id = _publish(phase)
    gh = FakeGh()

    result = _land(phase, gh, draft=True)

    assert result.draft
    [(_title, body)] = gh.created
    assert revision_id in body
    assert "## Visual report" in body


def test_landing_the_same_revision_publishes_no_second_revision(phase: Phase) -> None:
    _prepare(phase)
    _packet(phase)
    first = _publish(phase)
    _land(phase, FakeGh())
    second = _publish(phase)
    assert first == second
    assert len(history(open_store(phase.store), report_subject(PHASE))) == 1


def test_lookup_and_republish_keep_an_earlier_revision(phase: Phase) -> None:
    first_head = _prepare(phase)
    first = _publish(phase)
    (phase.repo / "later.txt").write_text("later\n", encoding="utf-8")
    git(phase.repo, "add", "later.txt")
    git(phase.repo, "commit", "-qm", "later revision")
    second_head = Git(phase.repo).head()
    shutil.rmtree(phase.repo / ".suite/capture")
    _write_capture(phase.repo / ".suite/capture", second_head)
    second = _publish(phase)
    project = open_store(phase.store)
    found_first = find_visual_report(project, PHASE, first_head)
    found_second = find_visual_report(project, PHASE, second_head)
    assert found_first is not None and found_first["id"] == first
    assert found_second is not None and found_second["id"] == second
    git(phase.repo, "reset", "--hard", first_head)
    shutil.rmtree(phase.repo / ".suite/capture")
    _write_capture(phase.repo / ".suite/capture", first_head)
    republished = _publish(phase)
    assert republished == first
    assert len(history(open_store(phase.store), report_subject(PHASE))) == 2


def test_ready_landing_stops_when_the_capture_is_missing(phase: Phase) -> None:
    _prepare(phase)
    _packet(phase)
    shutil.rmtree(phase.repo / ".suite/capture")
    with pytest.raises(VisualEvidenceError, match=r"manifest\.json"):
        _land(phase, FakeGh())


@pytest.mark.parametrize("stale", [False, True])
def test_draft_landing_without_a_capture_at_head_has_no_report(phase: Phase, stale: bool) -> None:
    _prepare(phase)
    shutil.rmtree(phase.repo / ".suite/capture")
    if stale:
        _write_capture(phase.repo / ".suite/capture", "0" * 40)
    gh = FakeGh()

    assert _land(phase, gh, draft=True).draft

    [(_title, body)] = gh.created
    assert "## Visual report" not in body


def test_a_phase_outside_the_capture_scope_ignores_an_old_capture(phase: Phase) -> None:
    _prepare(phase, scope="ui/**")
    _packet(phase)
    shutil.rmtree(phase.repo / ".suite/capture")
    _write_capture(phase.repo / ".suite/capture", "0" * 40)
    gh = FakeGh()

    assert _land(phase, gh).result == "success"

    [(_title, body)] = gh.created
    assert "## Visual report" not in body


def test_ready_landing_publishes_the_report_when_capture_evidence_exists(phase: Phase) -> None:
    head = _prepare(phase)
    _packet(phase)
    gh = FakeGh()

    result = _land(phase, gh)

    assert result.result == "success"
    report = find_visual_report(open_store(phase.store), PHASE, head)
    assert report is not None
    [(_title, body)] = gh.created
    assert report["id"] in body
    assert "## Visual report" in body


def test_draft_landing_publishes_the_report_when_capture_evidence_exists(phase: Phase) -> None:
    head = _prepare(phase)
    gh = FakeGh()

    result = _land(phase, gh, draft=True)

    assert result.draft
    report = find_visual_report(open_store(phase.store), PHASE, head)
    assert report is not None
    [(_title, body)] = gh.created
    assert report["id"] in body


def _recapture(phase: Phase, color: str) -> None:
    shutil.rmtree(phase.repo / ".suite/capture")
    _write_capture(phase.repo / ".suite/capture", Git(phase.repo).head(), color)


def test_ready_landing_stops_when_the_screens_changed_after_the_review(phase: Phase) -> None:
    _prepare(phase)
    _packet(phase)
    _recapture(phase, "blue")
    gh = FakeGh()

    with pytest.raises(VisualEvidenceError, match="differ from the reviewed screens"):
        _land(phase, gh)

    assert gh.created == []


def test_ready_landing_stops_when_a_screen_was_removed_after_the_review(phase: Phase) -> None:
    _prepare(phase)
    cache = _seed_base(phase, ("home",))
    _record_images(phase)
    shutil.rmtree(cache)
    _seed_base(phase, ("home", "gone"))
    _packet(phase)
    gh = FakeGh()

    with pytest.raises(
        VisualEvidenceError,
        match=f"differ from the reviewed screens.*orchestra deliver start {PHASE}",
    ):
        _land(phase, gh)

    assert gh.created == []


@pytest.mark.parametrize("reviewed", [None, "0" * 40])
def test_ready_landing_stops_without_a_record_of_the_reviewed_images(
    phase: Phase, reviewed: str | None
) -> None:
    _prepare(phase)
    _packet(phase)
    _publish(phase)
    record_reviewed_images(
        phase_deliver_dir(phase.repo, PHASE), reviewed or "", "digest" if reviewed else None
    )
    gh = FakeGh()

    with pytest.raises(VisualEvidenceError, match="has no record of its images"):
        _land(phase, gh)

    assert gh.created == []


def test_ready_landing_replaces_a_report_of_other_images(phase: Phase) -> None:
    _prepare(phase)
    _packet(phase)
    first = _publish(phase)
    _recapture(phase, "blue")
    _record_images(phase)
    gh = FakeGh()

    assert _land(phase, gh).result == "success"

    [(_title, body)] = gh.created
    assert first not in body
    assert len(history(open_store(phase.store), report_subject(PHASE))) == 2


def test_ready_landing_keeps_the_report_of_the_reviewed_images(phase: Phase) -> None:
    head = _prepare(phase)
    _packet(phase)
    first = _publish(phase, reviewed=head)
    _recapture(phase, "blue")
    gh = FakeGh()

    assert _land(phase, gh).result == "success"

    [(_title, body)] = gh.created
    assert first in body


def test_incomplete_capture_stops_publication(phase: Phase) -> None:
    _prepare(phase)
    (phase.repo / ".suite/capture/walkthrough.webm").unlink()
    with pytest.raises(VisualEvidenceError, match=r"walkthrough\.webm"):
        _publish(phase)


def test_ready_landing_stops_when_the_report_cannot_be_built(phase: Phase) -> None:
    _prepare(phase)
    _packet(phase)
    (phase.repo / ".suite/capture/walkthrough.webm").unlink()
    with pytest.raises(VisualEvidenceError, match=r"walkthrough\.webm"):
        _land(phase, FakeGh())


def test_the_report_leads_with_the_tour_before_the_other_screens(phase: Phase) -> None:
    head = _prepare(phase)
    _write_tour(phase_deliver_dir(phase.repo, PHASE), head)
    revision_id = _publish(phase)

    html = export(open_store(phase.store), revision_id, by_id=True).decode()

    assert "The review leads with the tour." in html
    assert html.count("data:video/webm;base64,") == 2
    assert 'alt="Before review-1280.png"' in html
    assert html.index("The review leads with the tour.") < html.index("<h2>home-390.png</h2>")


def test_a_capture_without_video_leaves_video_out_of_report_and_media(phase: Phase) -> None:
    head = _prepare(phase)
    capture = phase.repo / ".suite/capture"
    shutil.rmtree(capture)
    _write_capture(capture, head, video=False)
    revision_id = _publish(phase)

    html = export(open_store(phase.store), revision_id, by_id=True).decode()
    assert "data:video/webm" not in html
    media = phase_deliver_dir(phase.repo, PHASE) / "visual" / head
    manifest = json.loads((media / "manifest.json").read_text(encoding="utf-8"))
    assert "video" not in manifest
    assert "walkthrough.webm" not in manifest["files"]
    assert not (media / "walkthrough.webm").exists()


def test_republish_adds_a_tour_captured_after_the_first_report(phase: Phase) -> None:
    head = _prepare(phase)
    first = _publish(phase)
    _write_tour(phase_deliver_dir(phase.repo, PHASE), head)

    second = _publish(phase)

    assert second != first
    html = export(open_store(phase.store), second, by_id=True).decode()
    assert "The review leads with the tour." in html


def test_report_retains_the_reviewed_tour_for_the_landed_head(phase: Phase) -> None:
    reviewed = _prepare(phase)
    log = phase_deliver_dir(phase.repo, PHASE)
    _write_tour(log, reviewed, sentence="The reviewed tour stays.")
    git(phase.repo, "commit", "--allow-empty", "-qm", "landed head")
    landed = Git(phase.repo).head()
    assert landed != reviewed
    capture = phase.repo / ".suite/capture"
    shutil.rmtree(capture)
    _write_capture(capture, landed)

    revision_id = _publish(phase, reviewed=reviewed)

    manifest = read_tour_media(log, landed)
    assert manifest is not None and manifest.revision == landed
    assert (log / "tour" / landed / "scenario.webm").read_bytes() == b"tour-clip"
    html = export(open_store(phase.store), revision_id, by_id=True).decode()
    assert "The reviewed tour stays." in html


def test_a_corrupt_tour_is_left_out_of_the_report(phase: Phase) -> None:
    head = _prepare(phase)
    directory = phase_deliver_dir(phase.repo, PHASE) / "tour" / head
    directory.mkdir(parents=True)
    (directory / "manifest.json").write_text("{", encoding="utf-8")

    revision_id = _publish(phase)

    html = export(open_store(phase.store), revision_id, by_id=True).decode()
    assert "The review leads with the tour." not in html
    assert "data:image/webp;base64," in html


def test_a_phase_without_visual_config_has_no_report(phase: Phase) -> None:
    with (phase.repo / "orchestra.toml").open("a", encoding="utf-8") as policy:
        policy.write('\n[land]\nadapter = "github-pr"\nmerge = "human"\n')
    git(phase.repo, "add", "orchestra.toml")
    git(phase.repo, "commit", "-qm", "land policy")
    _review_repo_head(phase)
    _packet(phase)
    project = open_store(phase.store)
    assert (
        publish_visual_report(
            project, phase.repo, PHASE, "main", phase.store / "visual-log", reviewed=None
        )
        is None
    )
    gh = FakeGh()
    _land(phase, gh)
    [(_title, body)] = gh.created
    assert "## Visual report" not in body
    assert load_project_config(phase.repo).review.visual is None


def test_landing_repairs_missing_retained_media(phase: Phase) -> None:
    head = _prepare(phase)
    _packet(phase)
    first = _publish(phase, reviewed=head)
    image = phase_deliver_dir(phase.repo, PHASE) / "visual" / head / "home-390-after.webp"
    image.unlink()

    assert _land(phase, FakeGh()).result == "success"

    assert image.is_file()
    assert _publish(phase, reviewed=head) == first


def test_landing_rejects_corrupt_retained_manifest(phase: Phase) -> None:
    head = _prepare(phase)
    _packet(phase)
    _publish(phase, reviewed=head)
    manifest = phase_deliver_dir(phase.repo, PHASE) / "visual" / head / "manifest.json"
    manifest.write_text("{", encoding="utf-8")

    with pytest.raises(VisualEvidenceError, match=r"manifest\.json:"):
        _land(phase, FakeGh())
