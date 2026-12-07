from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

import pytest

from orchestra.canon.extensions import list_plugins
from orchestra.tuner.profiles import discovery
from orchestra.tuner.profiles.contract import Detection, ProfileError, Repository
from orchestra.tuner.profiles.discovery import discover, load_detectors


def _repo(root: Path, *tracked: str, untracked: tuple[str, ...] = ()) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    for name in (*tracked, *untracked):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{}" if path.name == "package.json" else "")
    if tracked:
        subprocess.run(["git", "add", "--", *tracked], cwd=root, check=True)
    return root


def _directories(root: Path) -> dict[str, tuple[str, ...]]:
    return {profile.stack: profile.directories for profile in discover(root).profiles}


def test_each_stack_is_detected_from_its_marker_file(tmp_path: Path) -> None:
    root = _repo(
        tmp_path, "pyproject.toml", "web/package.json", "crates/a/Cargo.toml", "svc/go.mod"
    )

    assert _directories(root) == {
        "go": ("svc",),
        "node": ("web",),
        "python": ("",),
        "rust": ("crates/a",),
    }


def test_untracked_markers_are_ignored(tmp_path: Path) -> None:
    root = _repo(tmp_path, "go.mod", untracked=("node_modules/x/package.json",))

    assert _directories(root) == {"go": ("",)}


def test_markers_deeper_than_two_directories_are_skipped_with_a_reason(tmp_path: Path) -> None:
    root = _repo(tmp_path, "a/b/c/go.mod")

    found = discover(root)

    assert found.profiles == ()
    assert [skip.directory for skip in found.skipped] == ["a/b/c"]
    assert "go.mod" in found.skipped[0].reason


def test_the_four_detectors_are_registered_plugins() -> None:
    ids = sorted(plugin.plugin_id for plugin in list_plugins("tuner.profiles"))

    assert ids == ["go", "node", "python", "rust"]


class _Broken:
    markers: tuple[str, ...] = ("go.mod",)

    def detect(self, repository: Repository, directories: tuple[str, ...]) -> Detection:
        raise KeyError("boom")


def test_a_detector_that_raises_fails_discovery(tmp_path: Path) -> None:
    root = _repo(tmp_path, "go.mod")

    with pytest.raises(ProfileError, match="broken"):
        discover(root, {"broken": _Broken()})


class _Entry:
    def __init__(self, load: Callable[[], object]) -> None:
        self.load: Callable[[], object] = load


def _missing_module() -> object:
    raise ImportError("gone")


@pytest.mark.parametrize(
    ("load", "message"),
    [(_missing_module, "cannot load"), (lambda: object, "does not satisfy")],
)
def test_a_detector_that_cannot_load_fails_discovery(
    monkeypatch: pytest.MonkeyPatch, load: Callable[[], object], message: str
) -> None:
    monkeypatch.setattr(discovery, "resolve_plugin", lambda _scope, _id: _Entry(load))

    with pytest.raises(ProfileError, match=message):
        load_detectors()


def test_a_directory_without_git_fails_discovery(tmp_path: Path) -> None:
    with pytest.raises(ProfileError):
        discover(tmp_path, {})
