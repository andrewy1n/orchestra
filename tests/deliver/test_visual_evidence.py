from __future__ import annotations

import hashlib
import json
import shlex
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from PIL import Image

from orchestra.conductor.landing.visual_report import build_visual_report
from orchestra.conductor.verification.review.visual_evidence import (
    Chapter,
    VisualEvidenceError,
    read_visual_evidence,
    visual_digest,
)
from orchestra.config.project_config import ProjectConfigError, load_project_config
from orchestra.tools import Git

CONFIG = """
[verify.unit]
runner = ["pytest", "{tests}", "--junitxml={report}"]

[deliver]
worktree_setup = "touch ready"

[checks.capture]
kind = "dynamic"
command = "sh capture.sh"

[review.visual]
check = "capture"
output_dir = ".suite/capture"
runner_tag = "vision"
dashboard_url = "http://localhost:8765"
"""


def _repo(
    tmp_path: Path,
    *,
    fail: bool = False,
    base_screens: dict[str, str] | None = None,
    head_screens: dict[str, str] | None = None,
    video: bool = True,
) -> tuple[Path, str, Path]:
    root = tmp_path / "repo"
    root.mkdir()
    git = Git(root)
    git.text("init", "-q")
    git.text("config", "user.email", "test@example.com")
    git.text("config", "user.name", "test")
    calls = tmp_path / "calls"
    capture = (
        "set -eu\n"
        "test -f ready\n"
        f"echo capture >> {shlex.quote(str(calls))}\n"
        "mkdir -p .suite/capture\n"
        "cp templates/* .suite/capture/\n"
        'sed "s/BASE/$(git rev-parse HEAD)/" template.json > .suite/capture/manifest.json\n'
    )
    (root / "capture.sh").write_text(
        'echo "capture unavailable" >&2; exit 3\n' if fail else capture, encoding="utf-8"
    )
    templates = root / "templates"
    _write_capture(templates, base_screens or {"equal": "red", "changed": "blue"}, video=video)
    (templates / "manifest.json").rename(root / "template.json")
    (root / "orchestra.toml").write_text(CONFIG, encoding="utf-8")
    git.text("add", ".")
    git.text("commit", "-qm", "base")
    base = git.head()
    git.text("commit", "--allow-empty", "-qm", "head")
    output = root / ".suite/capture"
    _write_capture(
        output,
        head_screens or {"equal": "red", "changed": "red", "new": "red"},
        git.head(),
        video=video,
    )
    return root, base, calls


def _write_capture(
    path: Path, screens: dict[str, str], revision: str = "BASE", *, video: bool = True
) -> None:
    path.mkdir(parents=True)
    images: list[str] = []
    for screen, color in screens.items():
        for width in (390, 1280):
            name = f"{screen}-{width}.png"
            with Image.new("RGB", (width, 1), color) as image:
                image.save(path / name, compress_level=0 if revision == "BASE" else 9)
            images.append(name)
    manifest: dict[str, object] = {
        "revision": revision,
        "images": images,
    }
    if video:
        (path / "walkthrough.webm").write_bytes(b"video")
        manifest["video"] = "walkthrough.webm"
        if revision != "BASE":
            manifest["chapters"] = [
                {"screen": screen, "start": index * 2} for index, screen in enumerate(screens)
            ]
    (path / "manifest.json").write_text(
        json.dumps(manifest),
        encoding="utf-8",
    )


def test_visual_evidence_pairs_decoded_changes_and_reuses_base(tmp_path: Path) -> None:
    root, base, calls = _repo(tmp_path)
    config = load_project_config(root)
    assert config.review.visual is not None
    assert config.review.visual.runner_tag == "vision"
    assert config.review.visual.dashboard_url == "http://localhost:8765"
    evidence = read_visual_evidence(root, config, base, tmp_path / "log")
    assert evidence.before_reason is None
    assert evidence.chapters == (Chapter("equal", 0), Chapter("changed", 2), Chapter("new", 4))
    assert evidence.video == root / ".suite/capture/walkthrough.webm"
    assert [pair.after.name for pair in evidence.pairs] == [
        "changed-1280.png",
        "changed-390.png",
        "new-1280.png",
        "new-390.png",
    ]
    assert evidence.pairs[0].before == tmp_path / "log/visual-base" / base / "changed-1280.png"
    assert evidence.pairs[0].before is not None and evidence.pairs[0].before.is_file()
    assert evidence.pairs[2].before is None
    assert read_visual_evidence(root, config, base, tmp_path / "log") == evidence
    assert calls.read_text(encoding="utf-8").splitlines() == ["capture"]


def test_a_screen_only_the_base_has_is_a_removed_screen(tmp_path: Path) -> None:
    root, base, _ = _repo(tmp_path)
    config = load_project_config(root)
    log = tmp_path / "log"
    original = read_visual_evidence(root, config, base, log)
    output = root / ".suite/capture"
    shutil.rmtree(output)
    _write_capture(output, {"equal": "red", "new": "red"}, Git(root).head())

    evidence = read_visual_evidence(root, config, base, log)

    assert evidence.removed == (
        log / "visual-base" / base / "changed-1280.png",
        log / "visual-base" / base / "changed-390.png",
    )
    assert evidence.pairs == tuple(pair for pair in original.pairs if pair.before is None)
    assert evidence.unchanged == original.unchanged
    assert evidence.chapters == (Chapter("equal", 0), Chapter("new", 2))


def test_the_digest_without_a_removed_image_is_the_digest_of_the_pairs(tmp_path: Path) -> None:
    root, base, _ = _repo(tmp_path)
    evidence = read_visual_evidence(root, load_project_config(root), base, tmp_path / "log")
    expected = hashlib.sha256()
    for pair in evidence.pairs:
        expected.update(f"{pair.after.name}\n".encode())
        before = pair.before.read_bytes() if pair.before is not None else b""
        expected.update(hashlib.sha256(before).digest())
        expected.update(hashlib.sha256(pair.after.read_bytes()).digest())

    assert evidence.removed == ()
    assert visual_digest(evidence) == expected.hexdigest()


def test_a_removed_image_changes_the_digest(tmp_path: Path) -> None:
    root, base, _ = _repo(tmp_path)
    output = root / ".suite/capture"
    shutil.rmtree(output)
    _write_capture(output, {"equal": "red", "new": "red"}, Git(root).head())
    evidence = read_visual_evidence(root, load_project_config(root), base, tmp_path / "log")

    assert visual_digest(evidence) != visual_digest(replace(evidence, removed=()))


def test_a_screen_that_changes_at_one_width_keeps_its_equal_width_apart(tmp_path: Path) -> None:
    root, base, _ = _repo(tmp_path)
    shutil.rmtree(root / ".suite/capture")
    _write_capture(root / ".suite/capture", {"equal": "red", "changed": "blue"}, Git(root).head())
    with Image.new("RGB", (390, 1), "red") as image:
        image.save(root / ".suite/capture/changed-390.png")

    evidence = read_visual_evidence(root, load_project_config(root), base, tmp_path / "log")

    assert [pair.after.name for pair in evidence.pairs] == ["changed-390.png"]
    assert [pair.after.name for pair in evidence.unchanged] == [
        "changed-1280.png",
        "equal-1280.png",
        "equal-390.png",
    ]
    report = build_visual_report("p1", Git(root).head(), evidence).decode()
    assert 'alt="Before changed-390.png"' in report and 'alt="After changed-390.png"' in report
    changed, unchanged = report.split("Unchanged screens")
    assert 'alt="Before and after changed-1280.png"' in changed
    assert "equal-" not in changed
    for width in (390, 1280):
        assert f'alt="Before and after equal-{width}.png"' in unchanged


def test_failed_base_capture_keeps_head_and_reports_reason(tmp_path: Path) -> None:
    root, base, _ = _repo(tmp_path, fail=True)
    evidence = read_visual_evidence(root, load_project_config(root), base, tmp_path / "log")
    assert evidence.before_reason and "capture unavailable" in evidence.before_reason
    assert len(evidence.pairs) == 6
    assert all(pair.before is None for pair in evidence.pairs)


def test_a_capture_without_video_keeps_screen_results_and_omits_the_report_video(
    tmp_path: Path,
) -> None:
    root, base, _ = _repo(
        tmp_path,
        base_screens={"equal": "red", "changed": "blue", "gone": "green"},
        head_screens={"equal": "red", "changed": "red", "new": "red"},
        video=False,
    )
    evidence = read_visual_evidence(root, load_project_config(root), base, tmp_path / "log")
    assert evidence.video is None
    assert evidence.chapters == ()
    assert [pair.after.name for pair in evidence.pairs] == [
        "changed-1280.png",
        "changed-390.png",
        "new-1280.png",
        "new-390.png",
    ]
    assert [pair.after.name for pair in evidence.unchanged] == [
        "equal-1280.png",
        "equal-390.png",
    ]
    assert [path.name for path in evidence.removed] == ["gone-1280.png", "gone-390.png"]
    report = build_visual_report("p1", Git(root).head(), evidence).decode()
    assert "data:video/webm" not in report
    assert 'alt="After changed-1280.png"' in report
    assert 'alt="Before gone-1280.png"' in report


def test_chapters_without_video_at_head_are_refused(tmp_path: Path) -> None:
    root, base, _ = _repo(tmp_path, video=False)
    manifest = root / ".suite/capture/manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["chapters"] = [{"screen": "equal", "start": 0}]
    manifest.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(VisualEvidenceError, match="chapters need video"):
        read_visual_evidence(root, load_project_config(root), base, tmp_path / "log")


@pytest.mark.parametrize(
    ("filename", "message"),
    [
        ("manifest.json", "manifest.json"),
        ("equal-390.png", "equal-390.png"),
        ("walkthrough.webm", "walkthrough.webm"),
    ],
)
def test_incomplete_head_capture_is_refused(tmp_path: Path, filename: str, message: str) -> None:
    root, base, calls = _repo(tmp_path)
    (root / ".suite/capture" / filename).unlink()
    with pytest.raises(VisualEvidenceError, match=message):
        read_visual_evidence(root, load_project_config(root), base, tmp_path / "log")
    assert not calls.exists()


def test_directory_in_place_of_head_video_is_refused(tmp_path: Path) -> None:
    root, base, calls = _repo(tmp_path)
    video = root / ".suite/capture/walkthrough.webm"
    video.unlink()
    video.mkdir()
    with pytest.raises(VisualEvidenceError, match="video is not a regular file"):
        read_visual_evidence(root, load_project_config(root), base, tmp_path / "log")
    assert not calls.exists()


def test_stale_head_capture_is_refused(tmp_path: Path) -> None:
    root, base, _ = _repo(tmp_path)
    manifest = root / ".suite/capture/manifest.json"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(Git(root).head(), base),
        encoding="utf-8",
    )
    with pytest.raises(VisualEvidenceError, match="stale manifest revision"):
        read_visual_evidence(root, load_project_config(root), base, tmp_path / "log")


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ('check = "capture"', 'check = "missing"', "command check"),
        ('output_dir = ".suite/capture"', 'output_dir = "../capture"', "relative directory"),
        ('output_dir = ".suite/capture"', 'output_dir = ".suite/capture-head"', "not overlap"),
        ('output_dir = ".suite/capture"', 'output_dir = ".suite/capture-base/a"', "not overlap"),
        ('output_dir = ".suite/capture"', 'output_dir = ".suite"', "not overlap"),
        ('runner_tag = "vision"', "runner_tag = 1", "non-empty string"),
        (
            'dashboard_url = "http://localhost:8765"',
            'dashboard_url = "file:///tmp"',
            "HTTP or HTTPS",
        ),
        (
            'dashboard_url = "http://localhost:8765"',
            'dashboard_url = "http://localhost:8765/#/planning"',
            "no query or fragment",
        ),
        ('dashboard_url = "http://localhost:8765"', "", "dashboard_url is required"),
        ('runner_tag = "vision"', 'other = "vision"', "unknown key"),
    ],
)
def test_invalid_visual_config(tmp_path: Path, old: str, new: str, message: str) -> None:
    (tmp_path / "orchestra.toml").write_text(CONFIG.replace(old, new), encoding="utf-8")
    with pytest.raises(ProjectConfigError, match=message):
        load_project_config(tmp_path)


@pytest.mark.parametrize(
    ("chapters", "message"),
    [
        (None, "video needs chapters"),
        ([], "video needs chapters"),
        ([{"screen": "other", "start": 0}], "chapter screen"),
        ([{"screen": "equal", "start": 0}, {"screen": "equal", "start": 2}], "chapter screen"),
        ([{"screen": "equal", "start": "0"}], "chapter start"),
        ([{"screen": "equal", "start": True}], "chapter start"),
        ([{"screen": "equal", "start": float("nan")}], "chapter start"),
        ([{"screen": "equal", "start": 1}, {"screen": "changed", "start": 0}], "chapter start"),
        ([{"screen": "equal", "start": 0}], "each screen needs a chapter"),
        (
            [
                {"screen": "equal", "start": -1},
                {"screen": "changed", "start": 2},
                {"screen": "new", "start": 4},
            ],
            "chapter start",
        ),
        (
            [
                {"screen": "equal", "start": 0},
                {"screen": "changed", "start": 2},
                {"screen": "new", "start": float("inf")},
            ],
            "chapter start",
        ),
        (
            [
                {"screen": "equal", "start": 0},
                {"screen": "changed", "start": 0},
                {"screen": "new", "start": 2},
            ],
            "chapter start",
        ),
    ],
)
def test_invalid_head_chapters_are_refused(tmp_path: Path, chapters: object, message: str) -> None:
    root, base, calls = _repo(tmp_path)
    manifest = root / ".suite/capture/manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    if chapters is None:
        del data["chapters"]
    else:
        data["chapters"] = chapters
    manifest.write_text(json.dumps(data), encoding="utf-8")

    with pytest.raises(VisualEvidenceError, match=message):
        read_visual_evidence(root, load_project_config(root), base, tmp_path / "log")

    assert not calls.exists()


@pytest.mark.parametrize("starts", [(0, 20, 46), (0, 50, 110)])
def test_late_head_chapters_are_accepted(
    tmp_path: Path, starts: tuple[float, float, float]
) -> None:
    root, base, _ = _repo(tmp_path)
    manifest = root / ".suite/capture/manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    screens = ("equal", "changed", "new")
    data["chapters"] = [
        {"screen": screen, "start": start} for screen, start in zip(screens, starts, strict=True)
    ]
    manifest.write_text(json.dumps(data), encoding="utf-8")

    evidence = read_visual_evidence(root, load_project_config(root), base, tmp_path / "log")

    assert evidence.chapters == tuple(
        Chapter(screen, float(start)) for screen, start in zip(screens, starts, strict=True)
    )


def test_base_capture_setup_comes_from_project_policy(tmp_path: Path) -> None:
    root, base, calls = _repo(tmp_path)
    marker = tmp_path / "setup"
    setup = (
        f'echo "$PWD $ORCHESTRA_BASE_CHECKOUT" > {shlex.quote(str(marker))}; '
        'touch "$ORCHESTRA_BASE_CHECKOUT/prepared"'
    )
    capture = root / "capture.sh"
    git = Git(root)
    git.text("checkout", "-q", base)
    capture.write_text(
        capture.read_text(encoding="utf-8").replace("test -f ready", "test -f prepared"),
        encoding="utf-8",
    )
    git.text("commit", "-qam", "require setup")
    base = git.head()
    git.text("commit", "--allow-empty", "-qm", "next")
    output = root / ".suite/capture"
    shutil.rmtree(output)
    _write_capture(output, {"equal": "red"}, git.head())
    config = replace(load_project_config(root), base_capture_setup=setup)
    evidence = read_visual_evidence(root, config, base, tmp_path / "log")
    assert evidence.before_reason is None
    assert calls.read_text(encoding="utf-8").splitlines() == ["capture"]
    cwd, checkout = marker.read_text(encoding="utf-8").split()
    assert Path(cwd).resolve() == root.resolve()
    assert Path(checkout).name == "checkout"


def test_base_capture_setup_failure_is_reported(tmp_path: Path) -> None:
    root, base, calls = _repo(tmp_path)
    config = replace(load_project_config(root), base_capture_setup="echo nope >&2; exit 4")
    evidence = read_visual_evidence(root, config, base, tmp_path / "log")
    assert evidence.before_reason is not None
    assert "nope" in evidence.before_reason
    assert not calls.exists()


def test_base_capture_policy_is_parsed_and_validated(tmp_path: Path) -> None:
    root, _base, _calls = _repo(tmp_path)
    path = root / "orchestra.toml"
    assert load_project_config(root).base_capture_setup is None
    path.write_text(CONFIG + '\n[base_capture]\nsetup = "true"\n', encoding="utf-8")
    assert load_project_config(root).base_capture_setup == "true"
    path.write_text(CONFIG + "\n[base_capture]\n", encoding="utf-8")
    with pytest.raises(ProjectConfigError, match=r"base_capture\.setup is required"):
        load_project_config(root)
    path.write_text(CONFIG + '\n[base_capture]\nother = "x"\n', encoding="utf-8")
    with pytest.raises(ProjectConfigError, match="unknown key"):
        load_project_config(root)
