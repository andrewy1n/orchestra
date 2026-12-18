from pathlib import Path

import pytest

from orchestra.tools import Git
from orchestra.tuner.selection.coverage_map import (
    CoverageMapError,
    FullSuite,
    build_coverage_map,
    read_coverage_map,
    select_test_files,
)


def test_build_and_select(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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
    (root / "pytest.ini").touch()
    (root / "shared.py").write_text("def shared():\n    return 1\n", encoding="utf-8")
    (root / "first.py").write_text("def first():\n    return 2\n", encoding="utf-8")
    (root / "test_first.py").write_text(
        "from first import first\nfrom shared import shared\n\n"
        "def test_first():\n    assert first() + shared() == 3\n",
        encoding="utf-8",
    )
    (root / "test_second.py").write_text(
        "from shared import shared\n\ndef test_second():\n    assert shared() == 1\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTEST_XDIST_AUTO_NUM_WORKERS", "2")
    destination = tmp_path / "store" / "coverage-map.json"

    built = build_coverage_map(root, destination)

    assert built.commit == git.head()
    assert built.entries["first.py"] == ("test_first.py",)
    assert built.entries["shared.py"] == ("test_first.py", "test_second.py")
    assert read_coverage_map(destination) == built
    assert select_test_files(destination, ["first.py", "shared.py"], source_roots=("pkg",)) == (
        "test_first.py",
        "test_second.py",
    )
    with pytest.raises(CoverageMapError, match="stale coverage map"):
        read_coverage_map(destination, expected_commit="0" * 40)
    assert select_test_files(
        destination, ["first.py", "unseen.py"], source_roots=("pkg",)
    ) == FullSuite("unmapped-path", "unseen.py")
    assert select_test_files(destination, ["first.py", "README.md"], source_roots=("pkg",)) == (
        "test_first.py",
    )
    assert select_test_files(
        destination, ["first.py", "pkg/schemas/a.json"], source_roots=("pkg",)
    ) == FullSuite("unmapped-path", "pkg/schemas/a.json")
    for path in ("orchestra.toml", "pyproject.toml", "uv.lock", "nested/conftest.py"):
        assert select_test_files(destination, [path], source_roots=("pkg",)) == FullSuite(
            "suite-wide-change", path
        )


@pytest.mark.parametrize(
    "contents",
    [
        "{",
        '{"schema_version": true, "commit": "' + "a" * 40 + '", "entries": {}}',
        '{"schema_version": 1, "commit": "bad", "entries": {"source.py": ["test.py"]}}',
        '{"schema_version": 1, "commit": "'
        + "a" * 40
        + '", "entries": {"source.py": ["../test.py"]}}',
    ],
)
def test_missing_and_malformed_map(tmp_path: Path, contents: str) -> None:
    path = tmp_path / "coverage-map.json"
    with pytest.raises(CoverageMapError, match="orchestra coverage-map fetch"):
        select_test_files(path, ["source.py"], source_roots=("pkg",))

    path.write_text(contents, encoding="utf-8")

    with pytest.raises(CoverageMapError, match="malformed coverage map"):
        select_test_files(path, ["source.py"], source_roots=("pkg",))


def test_build_survives_a_test_that_replaces_sqlite3_connect(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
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
    (root / "pytest.ini").touch()
    (root / "store.py").write_text("def store():\n    return 1\n", encoding="utf-8")
    (root / "test_store.py").write_text(
        "import sqlite3\nfrom store import store\n\n"
        "def test_store():\n"
        "    real = sqlite3.connect\n"
        "    def narrow(database, *, timeout=5.0):\n"
        "        return real(database, timeout=timeout)\n"
        "    sqlite3.connect = narrow\n"
        "    assert store() == 1\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("PYTEST_XDIST_AUTO_NUM_WORKERS", "1")

    built = build_coverage_map(root, tmp_path / "coverage-map.json")

    assert built.entries["store.py"] == ("test_store.py",)
