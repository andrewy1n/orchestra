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

from orchestra.conductor.landing.tour_media import TourManifest, read_tour_media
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
        video = data.get("video")
        if video is not None and (not isinstance(video, str) or video not in files):
            return False
        return all(Path(name).name == name and _has_file(directory, name) for name in files)
    except (OSError, ValueError) as error:
        raise VisualEvidenceError(f"{manifest}: {error}") from error


def _remove_stale(directory: Path, keep: set[str]) -> None:
    for path in directory.iterdir():
        if path.name not in keep and path.is_file():
            path.unlink()


def save_visual_media(log_dir: Path, revision: str, evidence: VisualEvidence, digest: str) -> None:
    """Write the head's WebP files and optional WebM, then publish their manifest."""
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

        manifest_data: dict[str, object] = {
            "revision": revision,
            "digest": digest,
            "screens": [screens[name] for name in sorted(screens)],
        }
        if evidence.video is not None:
            video = "walkthrough.webm"
            shutil.copyfile(evidence.video, stage / video)
            manifest_data["video"] = video
            manifest_data["chapters"] = [asdict(chapter) for chapter in evidence.chapters]
        files = sorted(stage.iterdir())
        manifest_data["files"] = [path.name for path in files]
        manifest = stage / "manifest.json"
        manifest.write_text(json.dumps(manifest_data), encoding="utf-8")
        with ProcessLock.open(directory) as lock:
            lock.acquire()
            (directory / manifest.name).unlink(missing_ok=True)
            _remove_stale(directory, {path.name for path in files})
            for path in files:
                path.replace(directory / path.name)
            manifest.replace(directory / manifest.name)


def _tour_files(manifest: TourManifest) -> list[str]:
    names = {manifest.script}
    for scenario in manifest.scenarios:
        names.add(scenario.clip)
        if scenario.screenshot is not None:
            names.add(scenario.screenshot)
        for image in scenario.images:
            names.add(image.after)
            if image.before is not None:
                names.add(image.before)
    return sorted(names)


def _tour_manifest_data(manifest: TourManifest, revision: str) -> dict[str, object]:
    scenarios: list[dict[str, object]] = []
    for scenario in manifest.scenarios:
        scenarios.append(
            {
                "id": scenario.id,
                "sentence": scenario.sentence,
                "new": scenario.new,
                "result": scenario.result,
                "error": scenario.error,
                "screenshot": scenario.screenshot,
                "clip": scenario.clip,
                "before_error": scenario.before_error,
                "images": [
                    {
                        "name": image.name,
                        "width": image.width,
                        "before": image.before,
                        "after": image.after,
                    }
                    for image in scenario.images
                ],
            }
        )
    return {
        "revision": revision,
        "base": manifest.base,
        "digest": manifest.digest,
        "script": manifest.script,
        "scenarios": scenarios,
    }


def retain_tour_media(log_dir: Path, revision: str, target: str) -> bool:
    """Copy a retained tour manifest and its named files to another revision."""
    manifest = read_tour_media(log_dir, revision)
    if manifest is None:
        return False
    if revision == target:
        return True
    files = _tour_files(manifest)
    source = log_dir / "tour" / revision
    directory = log_dir / "tour" / target
    directory.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory.parent) as staging:
        stage = Path(staging)
        for name in files:
            shutil.copyfile(source / name, stage / name)
        manifest_path = stage / "manifest.json"
        manifest_path.write_text(
            json.dumps(_tour_manifest_data(manifest, target)), encoding="utf-8"
        )
        with ProcessLock.open(directory) as lock:
            lock.acquire()
            (directory / manifest_path.name).unlink(missing_ok=True)
            _remove_stale(directory, {*files, manifest_path.name})
            for name in files:
                (stage / name).replace(directory / name)
            manifest_path.replace(directory / manifest_path.name)
    return True
