"""Retained demo manifests load when valid and refuse unsafe or invalid files."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from orchestra.conductor.landing.demo_media import DemoManifest, read_demo_media

REVISION = "a" * 40
BASE = "b" * 40


def _scenario(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "id": "open-review",
        "title": "Open the review tab",
        "short": "Review tab",
        "trigger": "GET /api/phase/review",
        "summary_before": "No structured proof",
        "summary_after": "Attention and demos are typed",
        "changed": True,
        "kind": "http",
        "before": "status=404",
        "after": "status=200",
        "files": ["dashboard/backend/review.py"],
    }
    payload.update(overrides)
    return payload


def _manifest(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "revision": REVISION,
        "base": BASE,
        "digest": "sha256:demo",
        "probe": "review-proof",
        "scenarios": [_scenario()],
    }
    payload.update(overrides)
    return payload


def _write(deliver: Path, payload: dict[str, object] | str, revision: str = REVISION) -> Path:
    directory = deliver / "demo" / revision
    directory.mkdir(parents=True)
    path = directory / "manifest.json"
    text = payload if isinstance(payload, str) else json.dumps(payload)
    path.write_text(text, encoding="utf-8")
    return path


def test_read_demo_media_returns_typed_manifest(tmp_path: Path) -> None:
    _write(tmp_path, _manifest())

    loaded = read_demo_media(tmp_path, REVISION)

    assert isinstance(loaded, DemoManifest)
    assert loaded.revision == REVISION
    assert loaded.base == BASE
    assert loaded.digest == "sha256:demo"
    assert loaded.probe == "review-proof"
    assert len(loaded.scenarios) == 1
    scenario = loaded.scenarios[0]
    assert scenario.id == "open-review"
    assert scenario.kind == "http"
    assert scenario.changed is True
    assert scenario.before == "status=404"
    assert scenario.after == "status=200"
    assert scenario.files == ("dashboard/backend/review.py",)
    assert read_demo_media(tmp_path, "c" * 40) is None
    assert read_demo_media(tmp_path / "missing", REVISION) is None


def test_read_demo_media_rejects_invalid_and_unsafe_manifests(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="invalid demo revision"):
        read_demo_media(tmp_path, "not-a-sha")

    _write(tmp_path, _manifest(revision="d" * 40))
    with pytest.raises(ValueError, match="revision"):
        read_demo_media(tmp_path, REVISION)

    other = tmp_path / "kind"
    _write(other, _manifest(scenarios=[_scenario(kind="binary")]))
    with pytest.raises(ValueError, match="kind"):
        read_demo_media(other, REVISION)

    oversized = tmp_path / "big"
    _write(oversized, _manifest(scenarios=[_scenario(before="x" * 65537)]))
    with pytest.raises(ValueError, match="65536"):
        read_demo_media(oversized, REVISION)

    too_many = tmp_path / "many"
    _write(too_many, _manifest(scenarios=[_scenario(id=str(index)) for index in range(21)]))
    with pytest.raises(ValueError, match="20 scenarios"):
        read_demo_media(too_many, REVISION)

    bad_file = tmp_path / "path"
    _write(bad_file, _manifest(scenarios=[_scenario(files=["../secret.py"])]))
    with pytest.raises(ValueError, match="POSIX"):
        read_demo_media(bad_file, REVISION)

    backslash = tmp_path / "slash"
    _write(backslash, _manifest(scenarios=[_scenario(files=["dashboard\\backend\\review.py"])]))
    with pytest.raises(ValueError, match="POSIX"):
        read_demo_media(backslash, REVISION)

    malformed = tmp_path / "json"
    _write(malformed, "{")
    with pytest.raises(ValueError, match="malformed"):
        read_demo_media(malformed, REVISION)

    linked_demo = tmp_path / "linked-demo"
    real = tmp_path / "real-demo"
    _write(real, _manifest())
    linked_demo.mkdir()
    (linked_demo / "demo").symlink_to(real / "demo")
    with pytest.raises(ValueError, match="symlink"):
        read_demo_media(linked_demo, REVISION)

    linked_revision = tmp_path / "linked-revision"
    target = tmp_path / "revision-target"
    _write(target, _manifest())
    (linked_revision / "demo").mkdir(parents=True)
    (linked_revision / "demo" / REVISION).symlink_to(target / "demo" / REVISION)
    with pytest.raises(ValueError, match="symlink"):
        read_demo_media(linked_revision, REVISION)

    linked_manifest = tmp_path / "linked-manifest"
    source = tmp_path / "manifest-target"
    written = _write(source, _manifest())
    dest = linked_manifest / "demo" / REVISION
    dest.mkdir(parents=True)
    (dest / "manifest.json").symlink_to(written)
    with pytest.raises(ValueError, match="symlink"):
        read_demo_media(linked_manifest, REVISION)
