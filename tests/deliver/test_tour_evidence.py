from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest

from orchestra.conductor.landing.tour_media import TourManifest, read_tour_media
from orchestra.conductor.verification.review.tour_evidence import (
    TourEvidenceError,
    capture_tour,
)
from orchestra.config.project_config import load_project_config
from orchestra.score.planning.blueprint import TourScenario, TourSpec
from orchestra.tools import Git

CONFIG = """
[verify.unit]
runner = ["pytest", "{tests}", "--junitxml={report}"]

[base_capture]
setup = 'echo base >> "$TOUR_PREPARE_LOG"'

[review.visual]
check = "capture"
output_dir = ".suite/capture"
dashboard_url = "http://localhost:8765"

[review.tour]
command = 'python3 "$ORCHESTRA_TOUR_SCRIPT"'
guide = "dashboard/frontend/e2e/tour/guide.md"
timeout = 30

[checks.capture]
kind = "dynamic"
command = "true"
"""

FAKE = """\
import json
import os
from pathlib import Path
from PIL import Image

out = Path(os.environ["ORCHESTRA_TOUR_OUT"])
revision = os.environ["ORCHESTRA_TOUR_REVISION"]
mode = os.environ.get("TOUR_TEST_MODE", "")
calls = os.environ.get("TOUR_CALLS")
if calls:
    with Path(calls).open("a") as handle:
        handle.write(revision + "\\n")
if mode == "command_fail":
    raise SystemExit("runner exploded")
if mode == "timeout":
    import time
    time.sleep(5)

def image(name, color, width, scenario="sample"):
    filename = f"{scenario}-{name}-{width}.png"
    Image.new("RGB", (width, 4), color).save(out / filename)
    return filename

def write(scenarios, clips=True, manifest=True):
    if manifest:
        (out / "manifest.json").write_text(json.dumps({"revision": revision, "scenarios": scenarios}))
    (out / "sample.webm").write_bytes(b"video-" + revision.encode())

if revision == "base":
    if mode == "base_missing":
        write([{"id": "other", "result": "passed", "images": []}])
    elif mode == "base_new_only":
        write([])
    else:
        images = [
            {"name": "home", "width": 1280, "file": image("home", "red", 1280)},
            {"name": "home", "width": 390, "file": image("home", "red", 390)},
        ]
        entry = {
            "id": "sample",
            "result": "failed" if mode == "base_partial" else "passed",
            "error": "old button missing" if mode == "base_partial" else None,
            "screenshot": None,
            "clip": "sample.webm",
            "images": images,
        }
        if mode == "base_partial":
            entry["images"] = images[:1]
            Image.new("RGB", (1280, 4), "red").save(out / "sample-failure.png")
            entry["screenshot"] = "sample-failure.png"
        write([entry])
else:
    if mode == "head_fail":
        Image.new("RGB", (1280, 4), "red").save(out / "sample-failure.png")
        write([{
            "id": "sample",
            "result": "failed",
            "error": "button missing",
            "screenshot": "sample-failure.png",
            "clip": "sample.webm",
            "images": [
                {"name": "home", "width": 1280, "file": image("home", "red", 1280)},
                {"name": "home", "width": 390, "file": image("home", "red", 390)},
            ],
        }])
    elif mode == "missing_clip":
        write([{
            "id": "sample",
            "result": "passed",
            "clip": None,
            "images": [
                {"name": "home", "width": 1280, "file": image("home", "red", 1280)},
            ],
        }])
    elif mode == "identical":
        write([{
            "id": "sample",
            "result": "passed",
            "clip": "sample.webm",
            "images": [
                {"name": "home", "width": 1280, "file": image("home", "red", 1280)},
                {"name": "home", "width": 390, "file": image("home", "red", 390)},
            ],
        }])
    elif mode == "missing_scenario":
        write([{"id": "other", "result": "passed", "clip": "sample.webm", "images": []}])
    elif mode == "extra_scenario":
        write([
            {"id": "sample", "result": "passed", "clip": "sample.webm",
             "images": [{"name": "home", "width": 1280, "file": image("home", "blue", 1280)}]},
            {"id": "extra", "result": "passed", "clip": "sample.webm",
             "images": [{"name": "home", "width": 1280, "file": image("home", "blue", 1280, "extra")}]},
        ])
    elif mode == "invalid_manifest":
        write([], manifest=False)
    else:
        images = [
            {"name": "home", "width": 1280, "file": image("home", "red", 1280)},
            {"name": "home", "width": 390, "file": image("home", "red", 390)},
            {"name": "details", "width": 1280, "file": image("details", "blue", 1280)},
            {"name": "details", "width": 390, "file": image("details", "blue", 390)},
        ]
        write([{
            "id": "sample",
            "result": "passed",
            "error": None,
            "screenshot": None,
            "clip": "sample.webm",
            "images": images,
        }])
"""

SPEC = TourSpec((TourScenario("sample", "Show the sample screen.", False),))


@pytest.fixture
def repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, str, Path, dict[str, Path]]:
    tree = tmp_path / "repo"
    tree.mkdir()
    git = Git(tree)
    git.text("init", "-q")
    git.text("config", "user.email", "tour@example.test")
    git.text("config", "user.name", "Tour Tests")
    (tree / ".gitignore").write_text(".suite/\n", encoding="utf-8")
    (tree / "orchestra.toml").write_text(CONFIG, encoding="utf-8")
    guide = tree / "dashboard/frontend/e2e/tour/guide.md"
    guide.parent.mkdir(parents=True)
    guide.write_text("guide\n", encoding="utf-8")
    git.text("add", ".")
    git.text("commit", "-qm", "base")
    base = git.head()
    (tree / "product.py").write_text("changed = True\n", encoding="utf-8")
    git.text("add", ".")
    git.text("commit", "-qm", "head")
    script = tree / ".suite/tour/fake.py"
    script.parent.mkdir(parents=True)
    script.write_text(FAKE, encoding="utf-8")
    log = tmp_path / "log"
    calls = tmp_path / "calls"
    prepare_log = tmp_path / "prepare"
    monkeypatch.setenv("TOUR_CALLS", str(calls))
    monkeypatch.setenv("TOUR_PREPARE_LOG", str(prepare_log))
    return tree, base, log, {"calls": calls, "prepare": prepare_log}


def _capture(
    repo: tuple[Path, str, Path, dict[str, Path]],
    *,
    spec: TourSpec = SPEC,
    script: Path | str = Path(".suite/tour/fake.py"),
    ui_defects: Sequence[str] = (),
    timeout: float | None = None,
) -> TourManifest:
    tree, base, log, _ = repo
    config = load_project_config(tree)
    return capture_tour(
        tree,
        base=base,
        log_dir=log,
        spec=spec,
        config=config,
        script=script,
        ui_defects=ui_defects,
        timeout=timeout,
    )


def test_capture_tour_retains_manifest_and_ignores_clip_digest(
    repo: tuple[Path, str, Path, dict[str, Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tree, base, log, paths = repo
    manifest = _capture(repo)
    assert manifest.base == base
    assert manifest.revision == Git(tree).head()
    assert manifest == read_tour_media(log, manifest.revision)
    scenario = manifest.scenarios[0]
    assert scenario.result == "passed"
    home = next(image for image in scenario.images if image.name == "home")
    assert home.before is not None
    assert scenario.clip == "sample.webm"
    assert (log / "tour" / manifest.revision / scenario.clip).is_file()
    assert paths["calls"].read_text(encoding="utf-8").splitlines().count("base") == 1
    assert paths["prepare"].read_text(encoding="utf-8").count("base") == 1
    assert Git(tree).text("worktree", "list", "--porcelain").count("worktree ") == 1
    capture = log / "tour" / manifest.revision / "sample.webm"
    capture.unlink()
    with pytest.raises(ValueError, match="clip"):
        read_tour_media(log, manifest.revision)


def test_capture_tour_keeps_partial_base_images_and_before_error(
    repo: tuple[Path, str, Path, dict[str, Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TOUR_TEST_MODE", "base_partial")
    manifest = _capture(repo)
    scenario = manifest.scenarios[0]
    assert scenario.before_error == "old button missing"
    assert len(scenario.images) == 4
    home_small = next(
        image for image in scenario.images if image.name == "home" and image.width == 390
    )
    assert home_small.before is None


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("head_fail", "sample"),
        ("identical", "sample"),
        ("missing_clip", "sample"),
        ("missing_scenario", "sample"),
        ("extra_scenario", "extra"),
        ("base_missing", "sample"),
        ("command_fail", "failed"),
        ("invalid_manifest", "manifest"),
    ],
)
def test_capture_tour_rejects_bad_runs(
    repo: tuple[Path, str, Path, dict[str, Path]],
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    message: str,
) -> None:
    tree, _base, log, _ = repo
    monkeypatch.setenv("TOUR_TEST_MODE", mode)
    with pytest.raises(TourEvidenceError, match=message):
        _capture(repo)
    assert not (log / "tour" / Git(tree).head()).exists()


def test_capture_tour_rejects_timeout(
    repo: tuple[Path, str, Path, dict[str, Path]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TOUR_TEST_MODE", "timeout")
    with pytest.raises(TourEvidenceError, match="timed out"):
        _capture(repo, timeout=0.2)


def test_reported_ui_defect_is_retained_as_failed(
    repo: tuple[Path, str, Path, dict[str, Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TOUR_TEST_MODE", "head_fail")
    manifest = _capture(repo, ui_defects=["sample"])
    scenario = manifest.scenarios[0]
    assert scenario.result == "failed"
    assert scenario.error and "button missing" in scenario.error
    assert scenario.screenshot is not None
    assert (repo[2] / "tour" / manifest.revision / scenario.screenshot).is_file()


def test_head_failure_does_not_prepare_the_base(
    repo: tuple[Path, str, Path, dict[str, Path]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _tree, _base, _log, paths = repo
    monkeypatch.setenv("TOUR_TEST_MODE", "head_fail")
    with pytest.raises(TourEvidenceError):
        _capture(repo)
    assert not paths["prepare"].exists()
    assert paths["calls"].read_text(encoding="utf-8").splitlines() == ["head"]
