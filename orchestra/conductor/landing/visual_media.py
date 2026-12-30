"""Keep the dashboard's media alongside the delivery logs."""

from __future__ import annotations

import json
import shutil
from contextlib import closing
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, TypedDict

from PIL import Image

from orchestra.conductor.verification.review.visual_evidence import (
    VisualEvidence,
    VisualEvidenceError,
)
from orchestra.config.project_config import is_string_mapping, string_list
from orchestra.tools.cli_tool import ProcessLock


class _Width(TypedDict):
    before: str | None
    after: str


class _Screen(TypedDict):
    name: str
    state: Literal["new", "changed", "unchanged"]
    images: dict[str, _Width]


def _has_file(directory: Path, name: str) -> bool:
    path = directory / name
    return path.is_file() and path.stat().st_size > 0


def has_visual_media(log_dir: Path, revision: str, digest: str) -> bool:
    """Check that the retained media for this report is still available."""
    directory = log_dir / "visual" / revision
    manifest = directory / "manifest.json"
    if not manifest.is_file():
        return False
    try:
        data: object = json.loads(manifest.read_text(encoding="utf-8"))
        if not is_string_mapping(data):
            raise VisualEvidenceError("manifest must be a JSON object")
        if (data.get("revision"), data.get("digest")) != (
            revision,
            digest,
        ):
            return False
        files = string_list(data.get("files"), "manifest.files")
        return "walkthrough.webm" in files and all(
            Path(name).name == name and _has_file(directory, name) for name in files
        )
    except (OSError, ValueError) as error:
        raise VisualEvidenceError(f"{manifest}: {error}") from error


def save_visual_media(log_dir: Path, revision: str, evidence: VisualEvidence, digest: str) -> None:
    """Write the head's WebP files and WebM, then publish their manifest."""
    directory = log_dir / "visual" / revision
    directory.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory.parent) as staging:
        stage = Path(staging)
        screens: dict[str, _Screen] = {}
        for pair in (*evidence.pairs, *evidence.unchanged):
            screen, _, width = pair.after.stem.rpartition("-")
            entry = screens.setdefault(screen, {"name": screen, "state": "unchanged", "images": {}})
            after = f"{pair.after.stem}-after.webp"
            with closing(Image.open(pair.after)) as image:
                image.save(stage / after, format="WEBP")
            before: str | None = None
            if pair.before is not None:
                before = f"{pair.after.stem}-before.webp"
                with closing(Image.open(pair.before)) as image:
                    image.save(stage / before, format="WEBP")
            entry["images"][width] = {"before": before, "after": after}
        for pair in evidence.pairs:
            entry = screens[pair.after.stem.rpartition("-")[0]]
            entry["state"] = (
                "changed" if any(image["before"] for image in entry["images"].values()) else "new"
            )

        video = "walkthrough.webm"
        shutil.copyfile(evidence.video, stage / video)
        files = sorted(stage.iterdir())
        manifest = stage / "manifest.json"
        manifest.write_text(
            json.dumps(
                {
                    "revision": revision,
                    "digest": digest,
                    "video": video,
                    "chapters": [asdict(chapter) for chapter in evidence.chapters],
                    "screens": [screens[name] for name in sorted(screens)],
                    "files": [path.name for path in files],
                }
            ),
            encoding="utf-8",
        )
        with ProcessLock.open(directory) as lock:
            lock.acquire()
            (directory / manifest.name).unlink(missing_ok=True)
            for path in files:
                path.replace(directory / path.name)
            manifest.replace(directory / manifest.name)
