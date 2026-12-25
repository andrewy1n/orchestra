"""Retain review media by head independently of the capture worktree."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from PIL import Image

from orchestra.conductor.landing.visual_media import has_visual_media, save_visual_media
from orchestra.conductor.verification.review.visual_evidence import (
    Chapter,
    ImagePair,
    VisualEvidence,
    visual_digest,
)


def test_saves_review_media_for_each_head(tmp_path: Path) -> None:
    capture = tmp_path / "capture"
    base = capture / "base"
    head = capture / "head"
    base.mkdir(parents=True)
    head.mkdir()
    changed: list[ImagePair] = []
    unchanged: list[ImagePair] = []
    for screen in ("changed", "unchanged", "new"):
        for width in (390, 1280):
            name = f"{screen}-{width}.png"
            after = head / name
            with Image.new("RGB", (width, 1), "red") as image:
                image.save(after)
            before = None
            if screen != "new":
                before = base / name
                color = "blue" if screen == "changed" and width == 390 else "red"
                with Image.new("RGB", (width, 1), color) as image:
                    image.save(before)
            group = (
                unchanged
                if screen == "unchanged" or (screen == "changed" and width == 1280)
                else changed
            )
            group.append(ImagePair(before, after))
    video = head / "walkthrough.webm"
    video.write_bytes(b"video")
    chapters = (Chapter("new", 0.5), Chapter("changed", 2.5), Chapter("unchanged", 4.5))
    evidence = VisualEvidence(tuple(changed), video, None, tuple(unchanged), chapters)
    digest = visual_digest(evidence)
    log = tmp_path / "deliver" / "phase"

    for revision in ("a" * 40, "b" * 40):
        save_visual_media(log, revision, evidence, digest)
    shutil.rmtree(capture)

    for revision in ("a" * 40, "b" * 40):
        media = log / "visual" / revision
        assert has_visual_media(log, revision, digest)
        manifest = json.loads((media / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["revision"] == revision
        assert manifest["digest"] == digest
        assert manifest["chapters"] == [
            {"screen": "new", "start": 0.5},
            {"screen": "changed", "start": 2.5},
            {"screen": "unchanged", "start": 4.5},
        ]
        assert (media / manifest["video"]).read_bytes() == b"video"
        assert {screen["name"]: screen["state"] for screen in manifest["screens"]} == {
            "changed": "changed",
            "new": "new",
            "unchanged": "unchanged",
        }
        for screen in manifest["screens"]:
            assert set(screen["images"]) == {"390", "1280"}
            for width, pair in screen["images"].items():
                with Image.open(media / pair["after"]) as after:
                    assert (after.format, after.width) == ("WEBP", int(width))
                if screen["state"] == "new":
                    assert pair["before"] is None
                else:
                    with Image.open(media / pair["before"]) as before:
                        assert (before.format, before.width) == ("WEBP", int(width))
