import json
import os
import stat
from pathlib import Path

import pytest

from orchestra import cli
from orchestra.tools import Git
from orchestra.tuner.selection.coverage_map import MAP_FILENAME, CoverageMapError, read_coverage_map
from orchestra.tuner.selection.coverage_map_fetch import (
    CoverageMapFetchError,
    fetch_coverage_map,
)

COMMIT = "a" * 40
CONFIG = """\
[verify.unit]
runner = ["python", "-m", "pytest", "{tests}", "--junitxml={report}"]

[verify.test-impacted]
base = "main"
source_roots = ["src"]
full_suite = ["test-all"]
max_map_age_days = 14
batches = [
  ["--confcutdir=tests/canon", "tests/canon"],
  ["--confcutdir=tests/tuner", "tests/tuner"],
  ["tests", "--ignore=tests/canon", "--ignore=tests/tuner"],
]

[ci.workflows]
schedule = ".github/workflows/scheduled.yml"
"""
VALID_MAP = {
    "schema_version": 1,
    "commit": COMMIT,
    "entries": {"pkg/mod.py": ["tests/test_mod.py"]},
}

GH_STUB = """#!/bin/sh
case "$1 $2" in
  "--version "*) echo "gh version 2.60.0" ;;
  "run list") printf '%s' "$STUB_RUNS" ;;
  "run download")
    [ -n "$STUB_MAP" ] || { echo "no valid artifacts found" >&2; exit 1; }
    while [ "$#" -gt 0 ]; do
      [ "$1" = "--dir" ] && dir="$2"
      shift
    done
    cp "$STUB_MAP" "$dir/coverage-map.json"
    ;;
  *) echo "unexpected: $*" >&2; exit 2 ;;
esac
"""


@pytest.fixture
def stub_gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    script = bin_dir / "gh"
    script.write_text(GH_STUB, encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    monkeypatch.setenv("STUB_RUNS", json.dumps([{"databaseId": 42}]))
    monkeypatch.delenv("STUB_MAP", raising=False)
    return bin_dir


def _artifact(tmp_path: Path, payload: object) -> Path:
    path = tmp_path / "artifact.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_fetch_stores_the_map_from_the_latest_successful_run(
    tmp_path: Path, stub_gh: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STUB_MAP", str(_artifact(tmp_path, VALID_MAP)))
    store = tmp_path / "store"

    stored = fetch_coverage_map(tmp_path, store, workflow="scheduled.yml", branch="main")

    assert stored == store / MAP_FILENAME
    assert json.loads(stored.read_text(encoding="utf-8")) == VALID_MAP
    assert read_coverage_map(stored).commit == COMMIT


def test_fetch_replaces_an_older_stored_map(
    tmp_path: Path, stub_gh: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = tmp_path / "store"
    store.mkdir()
    (store / MAP_FILENAME).write_text("old", encoding="utf-8")
    monkeypatch.setenv("STUB_MAP", str(_artifact(tmp_path, VALID_MAP)))

    fetch_coverage_map(tmp_path, store, workflow="scheduled.yml", branch="main")

    assert json.loads((store / MAP_FILENAME).read_text(encoding="utf-8")) == VALID_MAP


def _commits(root: Path, count: int) -> list[str]:
    git = Git(root)
    git.text("init", "-q")
    identity = ("-c", "user.name=Map Test", "-c", "user.email=map@example.test")
    made: list[str] = []
    for number in range(count):
        git.text(
            *identity, "-c", "commit.gpgsign=false", "commit", "--allow-empty", "-qm", str(number)
        )
        made.append(git.head())
    return made


@pytest.mark.parametrize("stored_is_newer", [True, False])
def test_fetch_keeps_the_map_built_at_the_later_commit(
    tmp_path: Path, stub_gh: Path, monkeypatch: pytest.MonkeyPatch, stored_is_newer: bool
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    older, newer = _commits(root, 2)
    store = tmp_path / "store"
    store.mkdir()
    stored, fetched = (newer, older) if stored_is_newer else (older, newer)
    (store / MAP_FILENAME).write_text(json.dumps({**VALID_MAP, "commit": stored}))
    monkeypatch.setenv("STUB_MAP", str(_artifact(tmp_path, {**VALID_MAP, "commit": fetched})))

    path = fetch_coverage_map(root, store, workflow="scheduled.yml", branch="main")

    assert read_coverage_map(path).commit == newer


def test_fetch_replaces_a_stored_map_whose_commit_is_not_in_the_clone(
    tmp_path: Path, stub_gh: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    (fetched,) = _commits(root, 1)
    store = tmp_path / "store"
    store.mkdir()
    (store / MAP_FILENAME).write_text(json.dumps({**VALID_MAP, "commit": "b" * 40}))
    monkeypatch.setenv("STUB_MAP", str(_artifact(tmp_path, {**VALID_MAP, "commit": fetched})))

    path = fetch_coverage_map(root, store, workflow="scheduled.yml", branch="main")

    assert read_coverage_map(path).commit == fetched


def test_fetch_names_missing_gh(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))

    with pytest.raises(CoverageMapFetchError) as raised:
        fetch_coverage_map(tmp_path, tmp_path / "store", workflow="scheduled.yml", branch="main")

    assert raised.value.reason == "gh-missing"


def test_fetch_names_missing_scheduled_run(
    tmp_path: Path, stub_gh: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STUB_RUNS", "[]")

    with pytest.raises(CoverageMapFetchError) as raised:
        fetch_coverage_map(tmp_path, tmp_path / "store", workflow="scheduled.yml", branch="main")

    assert raised.value.reason == "no-scheduled-run"


def test_fetch_names_missing_artifact(tmp_path: Path, stub_gh: Path) -> None:
    store = tmp_path / "store"

    with pytest.raises(CoverageMapFetchError) as raised:
        fetch_coverage_map(tmp_path, store, workflow="scheduled.yml", branch="main")

    assert raised.value.reason == "missing-artifact"
    assert not (store / MAP_FILENAME).exists()


def test_fetch_names_malformed_artifact_and_keeps_stored_map(
    tmp_path: Path, stub_gh: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = tmp_path / "store"
    store.mkdir()
    (store / MAP_FILENAME).write_text("kept", encoding="utf-8")
    monkeypatch.setenv("STUB_MAP", str(_artifact(tmp_path, {"schema_version": 1})))

    with pytest.raises(CoverageMapError, match="malformed coverage map"):
        fetch_coverage_map(tmp_path, store, workflow="scheduled.yml", branch="main")

    assert (store / MAP_FILENAME).read_text(encoding="utf-8") == "kept"


def test_fetch_command_reports_the_named_reason(
    tmp_path: Path, stub_gh: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    Git(root).text("init")
    (root / "orchestra.toml").write_text(CONFIG, encoding="utf-8")
    config = root / ".canon" / "config.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"format": "canon/1", "schemas": {}, "settings": {}}))

    code = cli.main(["coverage-map", "fetch", "--cwd", str(root), "--store", str(root / ".canon")])

    assert code != 0
    assert "missing-artifact" in capsys.readouterr().err


def test_fetch_command_reports_the_stored_path(
    tmp_path: Path,
    stub_gh: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    Git(root).text("init")
    (root / "orchestra.toml").write_text(CONFIG, encoding="utf-8")
    config = root / ".canon" / "config.json"
    config.parent.mkdir()
    config.write_text(json.dumps({"format": "canon/1", "schemas": {}, "settings": {}}))
    monkeypatch.setenv("STUB_MAP", str(_artifact(tmp_path, VALID_MAP)))

    code = cli.main(["coverage-map", "fetch", "--cwd", str(root), "--store", str(root / ".canon")])

    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["op"] == "coverage-map-fetch"
    assert report["commit"] == COMMIT
    assert read_coverage_map(Path(report["path"])).commit == COMMIT


def test_build_command_writes_entries_for_each_test(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "project"
    root.mkdir()
    git = Git(root)
    git.text("init")
    git.text(
        "-c",
        "user.name=Coverage Test",
        "-c",
        "user.email=coverage@example.test",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "--allow-empty",
        "-m",
        "Fixture",
    )
    (root / "orchestra.toml").write_text(CONFIG, encoding="utf-8")
    (root / "pytest.ini").touch()
    (root / "tests").mkdir()
    (root / "first.py").write_text("def first():\n    return 1\n", encoding="utf-8")
    (root / "second.py").write_text("def second():\n    return 2\n", encoding="utf-8")
    (root / "tests" / "test_first.py").write_text(
        "from first import first\n\ndef test_first():\n    assert first() == 1\n",
        encoding="utf-8",
    )
    (root / "tests" / "test_second.py").write_text(
        "from second import second\n\ndef test_second():\n    assert second() == 2\n",
        encoding="utf-8",
    )
    for tree in ("canon", "tuner"):
        (root / "tests" / tree).mkdir()
        (root / "tests" / tree / f"test_{tree}.py").write_text(
            "def test_pass():\n    assert True\n", encoding="utf-8"
        )
    monkeypatch.setenv("PYTEST_XDIST_AUTO_NUM_WORKERS", "2")
    monkeypatch.setenv("PYTHONPATH", str(root))
    out = tmp_path / "out" / "coverage-map.json"

    code = cli.main(["coverage-map", "build", "--cwd", str(root), "--out", str(out)])

    assert code == 0
    assert read_coverage_map(out).commit == git.head()
    assert json.loads(out.read_text(encoding="utf-8"))["entries"]["first.py"] == [
        "tests/test_first.py"
    ]
    assert json.loads(out.read_text(encoding="utf-8"))["entries"]["second.py"] == [
        "tests/test_second.py"
    ]
    assert json.loads(capsys.readouterr().out)["op"] == "coverage-map-build"
