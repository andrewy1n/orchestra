import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SOURCE_SUFFIXES = (".py", ".yml", ".yaml")
EXCLUDED_FOLDERS = {"tests"}


def _tracked_production_folders() -> set[str]:
    listing = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout.splitlines()
    folders: set[str] = set()
    for line in listing:
        parts = line.split("/")
        if len(parts) < 2 or not line.endswith(SOURCE_SUFFIXES):
            continue
        folder = parts[0]
        if folder in EXCLUDED_FOLDERS:
            continue
        if folder.startswith(".") and folder != ".github":
            continue
        if folder in {"vendor", "vendored", "node_modules", "third_party"}:
            continue
        folders.add(folder)
    return folders


def test_scan_python_yields_relative_path_and_module(tmp_path):
    import ast

    from tests.guard_scan import scan_python

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "ok.py").write_text("x = 1\n")
    found = list(scan_python(tmp_path, ("pkg",)))
    assert [str(path) for path, _ in found] == ["pkg/ok.py"]
    assert isinstance(found[0][1], ast.Module)


def test_scan_python_unparsable_file_fails(tmp_path):
    from tests.guard_scan import GuardScanError, scan_python

    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "ok.py").write_text("x = 1\n")
    (tmp_path / "pkg" / "broken.py").write_text("x = 1\ndef f(:\n    pass\n")
    with pytest.raises(GuardScanError) as raised:
        list(scan_python(tmp_path, ("pkg",)))
    message = str(raised.value)
    assert "broken.py" in message
    assert "2" in message


def test_load_entries_missing_allowlist_fails(tmp_path):
    from tests.guard_scan import GuardScanError, load_entries

    with pytest.raises(GuardScanError):
        load_entries(tmp_path / "missing_allowlist.txt")


def test_load_entries_unreadable_allowlist_fails(tmp_path):
    from tests.guard_scan import GuardScanError, load_entries

    unreadable = tmp_path / "allowlist.txt"
    unreadable.mkdir()
    with pytest.raises(GuardScanError):
        load_entries(unreadable)


def test_unmatched_entries_stale_entry_fails():
    from tests.guard_scan import unmatched_entries

    entries = ["a.py:f", "b.py:g", "c.py:h"]
    sites = ["a.py:f", "c.py:h"]
    assert list(unmatched_entries(entries, sites)) == ["b.py:g"]


def test_unmatched_entries_stale_entry_fails_returns_every_stale_entry():
    from tests.guard_scan import unmatched_entries

    assert list(unmatched_entries(["x", "y"], [])) == ["x", "y"]


def test_unmatched_entries_returns_nothing_when_all_match():
    from tests.guard_scan import unmatched_entries

    assert list(unmatched_entries(["x"], ["x", "z"])) == []


def test_default_roots_cover_production_folders():
    from tests.guard_scan import DEFAULT_ROOTS, NOT_SCANNED

    folders = _tracked_production_folders()
    assert folders
    uncovered = {f for f in folders if f not in DEFAULT_ROOTS and f not in NOT_SCANNED}
    assert not uncovered


def test_default_roots_cover_production_folders_include_github():
    from tests.guard_scan import DEFAULT_ROOTS

    assert ".github" in DEFAULT_ROOTS
    assert "tests" not in DEFAULT_ROOTS


def test_default_roots_cover_production_folders_explain_each_omission():
    from tests.guard_scan import NOT_SCANNED

    assert isinstance(NOT_SCANNED, dict)
    assert all(isinstance(reason, str) and reason.strip() for reason in NOT_SCANNED.values())


@pytest.mark.parametrize("skipped", ["node_modules", ".venv", ".worktrees"])
def test_scan_python_missing_root_and_skipped_parts_ignore_unparsable_skipped_folder(
    tmp_path, skipped
):
    from tests.guard_scan import scan_python

    (tmp_path / "pkg" / skipped).mkdir(parents=True)
    (tmp_path / "pkg" / "ok.py").write_text("x = 1\n")
    (tmp_path / "pkg" / skipped / "broken.py").write_text("def (:\n")
    found = list(scan_python(tmp_path, ("pkg",)))
    assert [str(path) for path, _ in found] == ["pkg/ok.py"]


def test_scan_python_missing_root_and_skipped_parts_raise_on_missing_root(tmp_path):
    from tests.guard_scan import GuardScanError, scan_python

    (tmp_path / "pkg").mkdir()
    with pytest.raises(GuardScanError):
        list(scan_python(tmp_path, ("pkg", "absent")))


def test_stale_not_scanned_or_declaration_every_key_is_a_tracked_top_level_folder():
    from tests.guard_scan import NOT_SCANNED, stale_not_scanned

    listing = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout.splitlines()
    tracked = {line.split("/")[0] for line in listing if "/" in line}
    assert stale_not_scanned(NOT_SCANNED, tracked) == []


def test_stale_not_scanned_or_declaration_seeded_missing_folder_is_returned():
    from tests.guard_scan import stale_not_scanned

    result = stale_not_scanned(
        {"examples": "sample", "gone_folder": "removed"}, {"examples", "orchestra"}
    )
    assert result == ["gone_folder"]
