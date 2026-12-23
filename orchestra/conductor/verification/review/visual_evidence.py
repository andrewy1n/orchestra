"""Read dashboard captures and pair images whose decoded pixels changed."""

from __future__ import annotations

import json
import os
import re
import shutil
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from stat import S_ISREG
from tempfile import TemporaryDirectory

from PIL import Image

from orchestra.canon.project_config import (
    CheckSpec,
    ProjectConfig,
    ProjectConfigError,
    is_string_mapping,
    string_list,
)
from orchestra.conductor.verification.levels.budget import verification_slot
from orchestra.tools import CliTool, Git, RunTimeout
from orchestra.tools.cli_tool import ProcessLock
from orchestra.tools.errors import ToolError


class VisualEvidenceError(ValueError):
    """The current capture cannot be used as evidence."""


@dataclass(frozen=True)
class ImagePair:
    before: Path | None
    after: Path


@dataclass(frozen=True)
class VisualEvidence:
    pairs: tuple[ImagePair, ...]
    video: Path
    before_reason: str | None
    unchanged_widths: tuple[ImagePair, ...] = ()


@dataclass(frozen=True)
class _Capture:
    images: dict[str, tuple[tuple[int, int], bytes]]
    video: Path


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


def _read_capture(directory: Path, revision: str) -> _Capture:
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
        if data.get("video") != "walkthrough.webm":
            raise VisualEvidenceError("manifest must name walkthrough.webm")
        video = _capture_path(directory, "walkthrough.webm")
        video_stat = video.stat()
        if not S_ISREG(video_stat.st_mode):
            raise VisualEvidenceError(f"video is not a regular file: {video.name}")
        if video_stat.st_size == 0:
            raise VisualEvidenceError(f"empty video: {video.name}")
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
    except (OSError, ValueError, Image.DecompressionBombError) as error:
        raise VisualEvidenceError(f"{manifest}: {error}") from error
    return _Capture(images, video)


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


def _base_capture(
    git: Git,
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
        return _read_capture(cache, revision)
    with verification_slot(check.id), ProcessLock.open(cache.parent) as lock:
        lock.acquire()
        if cache.is_dir():
            return _read_capture(cache, revision)
        with TemporaryDirectory(dir=cache.parent) as scratch:
            tree = Path(scratch) / "checkout"
            try:
                git.add_detached_worktree(tree, revision)
                if config.deliver.worktree_setup:
                    _run(config.deliver.worktree_setup, tree, 1800)
                _run(command, _capture_path(tree, check.cwd or "."), check.timeout)
                output = _capture_path(tree, output_dir)
                captured = _read_capture(output, revision)
                staged = Path(scratch) / "capture"
                shutil.copytree(output, staged)
            finally:
                if (tree / ".git").is_file():
                    git.text("worktree", "remove", "--force", str(tree))
            staged.rename(cache)
            return _Capture(captured.images, cache / captured.video.name)


def _screen(name: str) -> str:
    return name.rpartition("-")[0]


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
        base_capture = _base_capture(git, revision, cache, config, check, visual.output_dir)
        before_dir = cache
        before_images = base_capture.images
    except (OSError, ToolError, RunTimeout, VisualEvidenceError) as error:
        reason = f"merge-base capture unavailable: {error}"
    changed = {
        _screen(name) for name, pixels in after.images.items() if before_images.get(name) != pixels
    }
    pairs: list[ImagePair] = []
    unchanged_widths: list[ImagePair] = []
    for name, pixels in sorted(after.images.items()):
        if _screen(name) not in changed:
            continue
        before = before_dir / name if before_dir is not None and name in before_images else None
        group = unchanged_widths if before_images.get(name) == pixels else pairs
        group.append(ImagePair(before, output / name))
    return VisualEvidence(tuple(pairs), after.video, reason, tuple(unchanged_widths))
