"""Read dashboard captures and pair images whose decoded pixels changed."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISREG
from tempfile import TemporaryDirectory

from PIL import Image

from orchestra.conductor.verification.levels.budget import verification_slot
from orchestra.config.project_config import (
    CheckSpec,
    ProjectConfig,
    ProjectConfigError,
    is_string_mapping,
    string_list,
)
from orchestra.tools import CliTool, Git, RunTimeout
from orchestra.tools.cli_tool import ProcessLock
from orchestra.tools.errors import OrchestraError, ToolError

_REVIEWED_IMAGES = "visual-review.json"


class VisualEvidenceError(OrchestraError, ValueError):
    """The current capture cannot be used as evidence."""


@dataclass(frozen=True)
class ImagePair:
    before: Path | None
    after: Path


@dataclass(frozen=True)
class Chapter:
    screen: str
    start: float


@dataclass(frozen=True)
class VisualEvidence:
    pairs: tuple[ImagePair, ...]
    video: Path | None
    before_reason: str | None
    unchanged: tuple[ImagePair, ...] = ()
    chapters: tuple[Chapter, ...] = ()
    removed: tuple[Path, ...] = ()


@dataclass(frozen=True)
class _Capture:
    images: dict[str, tuple[tuple[int, int], bytes]]
    video: Path | None
    chapters: tuple[Chapter, ...]


def visual_digest(evidence: VisualEvidence) -> str:
    digest = hashlib.sha256()
    for pair in evidence.pairs:
        digest.update(f"{pair.after.name}\n".encode())
        for path in (pair.before, pair.after):
            content = path.read_bytes() if path is not None else b""
            digest.update(hashlib.sha256(content).digest())
    for path in evidence.removed:
        digest.update(f":removed:{path.name}\n".encode())
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def record_reviewed_images(log_dir: Path, revision: str, digest: str | None) -> None:
    """Store the digest of the images a passing review covered, or None to clear it."""
    path = log_dir / _REVIEWED_IMAGES
    if digest is None:
        path.unlink(missing_ok=True)
        return
    path.write_text(
        json.dumps({"revision": revision, "digest": digest, "opened_images": True}),
        encoding="utf-8",
    )


def reviewed_images(log_dir: Path, revision: str) -> str | None:
    """Return the digest of the images that the passing review of `revision` covered."""
    path = log_dir / _REVIEWED_IMAGES
    if not path.is_file():
        return None
    try:
        data: object = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise VisualEvidenceError(f"{path}: {error}") from error
    if not is_string_mapping(data):
        raise VisualEvidenceError(f"{path}: expected a JSON object")
    digest: object = data.get("digest")
    if (
        not isinstance(digest, str)
        or data.get("revision") != revision
        or data.get("opened_images") is not True
    ):
        return None
    return digest


def _capture_path(root: Path, name: str) -> Path:
    path = root / name
    if not path.resolve().is_relative_to(root.resolve()):
        raise VisualEvidenceError(f"capture path leaves the worktree: {path}")
    return path


def has_capture(worktree: Path, output_dir: str, revision: str) -> bool:
    """True when the capture manifest exists and names `revision`."""
    manifest = _capture_path(worktree, output_dir) / "manifest.json"
    if not manifest.is_file():
        return False
    data: object = json.loads(manifest.read_text(encoding="utf-8"))
    return is_string_mapping(data) and data.get("revision") == revision


def _read_chapters(value: object, screens: set[str]) -> tuple[Chapter, ...]:
    if not isinstance(value, list) or not value:
        raise VisualEvidenceError("manifest video needs chapters")
    chapters: list[Chapter] = []
    seen: set[str] = set()
    previous = -1.0
    entries: list[object] = value  # pyright: ignore[reportUnknownVariableType]  # JSON array items are validated individually.
    for entry in entries:
        if not is_string_mapping(entry):
            raise VisualEvidenceError("chapter must be a JSON object")
        screen, start = entry.get("screen"), entry.get("start")
        if not isinstance(screen, str) or screen not in screens or screen in seen:
            raise VisualEvidenceError(f"invalid or duplicate chapter screen: {screen!r}")
        if (
            isinstance(start, bool)
            or not isinstance(start, (int, float))
            or not math.isfinite(start)
            or not (start >= 0 and previous < start)
        ):
            raise VisualEvidenceError(f"invalid chapter start for {screen}: {start!r}")
        chapters.append(Chapter(screen, float(start)))
        previous = start
        seen.add(screen)
    if seen != screens:
        raise VisualEvidenceError("incomplete chapters: each screen needs a chapter")
    return tuple(chapters)


def _read_capture(directory: Path, revision: str, *, comparison: bool = False) -> _Capture:
    manifest = _capture_path(directory, "manifest.json")
    try:
        data: object = json.loads(manifest.read_text(encoding="utf-8"))
        if not is_string_mapping(data):
            raise VisualEvidenceError("manifest must be a JSON object")
        actual: object = data.get("revision")
        if not isinstance(actual, str) or not actual:
            raise VisualEvidenceError("manifest is missing its revision")
        if actual != revision:
            raise VisualEvidenceError(f"stale manifest revision {actual!r}, expected {revision}")
        names = string_list(data.get("images"), "manifest.images")
        if not names:
            raise VisualEvidenceError("manifest has no images")
        has_video = "video" in data
        has_chapters = "chapters" in data
        video: Path | None = None
        if has_video:
            if data.get("video") != "walkthrough.webm":
                raise VisualEvidenceError("manifest must name walkthrough.webm")
            video = _capture_path(directory, "walkthrough.webm")
            video_stat = video.stat()
            if not S_ISREG(video_stat.st_mode):
                raise VisualEvidenceError(f"video is not a regular file: {video.name}")
            if video_stat.st_size == 0:
                raise VisualEvidenceError(f"empty video: {video.name}")
        if has_video and not has_chapters and not comparison:
            raise VisualEvidenceError("manifest video needs chapters")
        if has_chapters and not has_video:
            raise VisualEvidenceError("manifest chapters need video")
        images: dict[str, tuple[tuple[int, int], bytes]] = {}
        widths: dict[str, set[int]] = {}
        for name in names:
            match = re.fullmatch(r"([a-z0-9-]+)-(390|1280)\.png", name)
            if match is None or name in images:
                raise VisualEvidenceError(f"invalid or duplicate image name: {name}")
            screen, width = match[1], int(match[2])
            with closing(Image.open(_capture_path(directory, name), formats=("PNG",))) as image:
                if image.width != width:
                    raise VisualEvidenceError(f"incorrect image width: {name}")
                images[name] = (image.size, image.convert("RGBA").tobytes())
            widths.setdefault(screen, set()).add(width)
        if any(sizes != {390, 1280} for sizes in widths.values()):
            raise VisualEvidenceError("incomplete capture: each screen needs both widths")
        if {path.name for path in directory.glob("*.png")} != images.keys():
            raise VisualEvidenceError("incomplete manifest: PNG files differ from the image list")
        # The merge base can predate chapters. Only its images are used for comparison.
        chapters = (
            _read_chapters(data.get("chapters"), set(widths)) if has_video and has_chapters else ()
        )
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise VisualEvidenceError(f"{manifest}: {error}") from error
    return _Capture(images, video, chapters)


def _run(command: str, cwd: Path, timeout: int) -> None:
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT"}
    }
    result = CliTool(cwd, timeout=timeout, env=env).capture_group(["sh", "-c", command])
    if result.returncode:
        detail = (result.stderr.strip() or result.stdout.strip())[-1000:]
        raise VisualEvidenceError(f"{command} exited {result.returncode}: {detail}")


BASE_CHECKOUT_ENV = "ORCHESTRA_BASE_CHECKOUT"


def prepare_base_capture(head: Path, tree: Path, config: ProjectConfig) -> None:
    """Prepare a merge-base checkout for the visual capture command."""
    if config.deliver.worktree_setup:
        _run(config.deliver.worktree_setup, tree, 1800)
    setup = config.base_capture_setup
    if setup is None:
        return
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT"}
    }
    env[BASE_CHECKOUT_ENV] = str(tree)
    result = CliTool(head, timeout=1800, env=env).capture_group(["sh", "-c", setup])
    if result.returncode:
        detail = (result.stderr.strip() or result.stdout.strip())[-1000:]
        raise VisualEvidenceError(f"{setup} exited {result.returncode}: {detail}")


def _base_capture(
    git: Git,
    head: Path,
    revision: str,
    cache: Path,
    config: ProjectConfig,
    check: CheckSpec,
    output_dir: str,
) -> _Capture:
    command = check.command
    if command is None:
        raise ProjectConfigError(f"review.visual.check must name a command check: {check.id}")
    cache.parent.mkdir(parents=True, exist_ok=True)
    if cache.is_dir():
        return _read_capture(cache, revision, comparison=True)
    with verification_slot(check.id), ProcessLock.open(cache.parent) as lock:
        lock.acquire()
        if cache.is_dir():
            return _read_capture(cache, revision, comparison=True)
        with TemporaryDirectory(dir=cache.parent) as scratch:
            tree = Path(scratch) / "checkout"
            try:
                git.add_detached_worktree(tree, revision)
                prepare_base_capture(head, tree, config)
                output = _capture_path(tree, output_dir)
                if output.exists():
                    shutil.rmtree(output)
                _run(command, _capture_path(tree, check.cwd or "."), check.timeout)
                output = _capture_path(tree, output_dir)
                captured = _read_capture(output, revision, comparison=True)
                staged = Path(scratch) / "capture"
                shutil.copytree(output, staged)
            finally:
                if (tree / ".git").is_file():
                    git.text("worktree", "remove", "--force", str(tree))
            staged.rename(cache)
            return _Capture(
                captured.images,
                cache / captured.video.name if captured.video is not None else None,
                captured.chapters,
            )


def read_visual_evidence(
    worktree: Path, config: ProjectConfig, base: str, log_dir: Path
) -> VisualEvidence:
    """Read HEAD evidence and reuse or capture the merge base under the delivery log directory."""
    visual = config.review.visual
    if visual is None:
        raise ProjectConfigError("review.visual is required to read visual evidence")
    check = config.checks.get(visual.check)
    if check is None or check.command is None:
        raise ProjectConfigError(f"review.visual.check must name a command check: {visual.check}")
    git = Git(worktree)
    head = git.head()
    output = _capture_path(worktree, visual.output_dir)
    after = _read_capture(output, head)
    before_dir: Path | None = None
    before_images: dict[str, tuple[tuple[int, int], bytes]] = {}
    reason: str | None = None
    try:
        revision = git.merge_base(base, head)
        cache = log_dir.resolve() / "visual-base" / revision
        base_capture = _base_capture(
            git, worktree, revision, cache, config, check, visual.output_dir
        )
        before_dir = cache
        before_images = base_capture.images
    except (OSError, ToolError, RunTimeout, VisualEvidenceError) as error:
        reason = f"merge-base capture unavailable: {error}"
    pairs: list[ImagePair] = []
    unchanged: list[ImagePair] = []
    for name, pixels in sorted(after.images.items()):
        before = before_dir / name if before_dir is not None and name in before_images else None
        group = unchanged if before_images.get(name) == pixels else pairs
        group.append(ImagePair(before, output / name))
    removed = (
        tuple(before_dir / name for name in sorted(before_images.keys() - after.images.keys()))
        if before_dir is not None
        else ()
    )
    return VisualEvidence(
        tuple(pairs), after.video, reason, tuple(unchanged), after.chapters, removed
    )
