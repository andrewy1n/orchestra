"""Find stack markers in tracked files and ask each detector for its proposal."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.extensions import PluginCatalogError, list_plugins, resolve_plugin
from orchestra.tools import Git, ToolError
from orchestra.tuner.profiles.contract import (
    Detection,
    Detector,
    ProfileError,
    Repository,
    Skip,
)

PROFILE_SCOPE = "tuner.profiles"
MAX_DEPTH = 2


@dataclass(frozen=True)
class StackProfile:
    stack: str
    directories: tuple[str, ...]
    detection: Detection


@dataclass(frozen=True)
class Discovery:
    profiles: tuple[StackProfile, ...]
    skipped: tuple[Skip, ...]


def discover(root: Path, detectors: Mapping[str, Detector] | None = None) -> Discovery:
    repository = Repository(root, _tracked_files(root))
    selected = load_detectors() if detectors is None else detectors
    profiles: list[StackProfile] = []
    skipped: list[Skip] = []
    for stack, detector in sorted(selected.items()):
        directories: set[str] = set()
        for path in sorted(repository.tracked):
            directory, _, name = path.rpartition("/")
            if name not in detector.markers:
                continue
            if directory.count("/") + bool(directory) > MAX_DEPTH:
                reason = f"{stack}: {name} is more than {MAX_DEPTH} directories deep"
                skipped.append(Skip(directory, reason))
            else:
                directories.add(directory)
        if not directories:
            continue
        found = tuple(sorted(directories))
        try:
            detection = detector.detect(repository, found)
        except Exception as error:
            raise ProfileError(
                f"detector {stack} failed: {type(error).__name__}: {error}"
            ) from error
        profiles.append(StackProfile(stack, found, detection))
        skipped.extend(detection.skipped)
    return Discovery(tuple(profiles), tuple(skipped))


def load_detectors() -> dict[str, Detector]:
    try:
        ids = [plugin.plugin_id for plugin in list_plugins(PROFILE_SCOPE)]
    except PluginCatalogError as error:
        raise ProfileError(str(error)) from error
    return {plugin_id: _load_detector(plugin_id) for plugin_id in ids}


def _load_detector(plugin_id: str) -> Detector:
    try:
        factory = resolve_plugin(PROFILE_SCOPE, plugin_id).load()
        detector = factory() if callable(factory) else None
    except Exception as error:
        raise ProfileError(
            f"detector {plugin_id} cannot load: {type(error).__name__}: {error}"
        ) from error
    if not isinstance(detector, Detector):
        raise ProfileError(f"detector {plugin_id} does not satisfy the detector contract")
    return detector


def _tracked_files(root: Path) -> frozenset[str]:
    try:
        result = Git(root).run("ls-files", "-z")
    except ToolError as error:
        raise ProfileError(f"cannot list tracked files: {error}") from error
    if result.returncode != 0:
        raise ProfileError(f"cannot list tracked files: {result.stderr.strip()}")
    return frozenset(path for path in result.stdout.split("\0") if path)
