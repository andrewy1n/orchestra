from __future__ import annotations

from pathlib import Path

from orchestra.conductor.verification.review.path_match import is_protected, load_patterns
from orchestra.conductor.verification.review.protected_paths import GUARD_OWNED_PATHS

REPO_ROOT = Path(__file__).resolve().parents[2]
LIST_REL = ".claude/gate-protected-paths.txt"


def test_guard_owned_paths_are_protected_by_list() -> None:
    patterns = load_patterns(REPO_ROOT.joinpath(LIST_REL).read_text())
    assert all(is_protected(path, patterns) for path in GUARD_OWNED_PATHS)


def test_guard_data_files_are_protected_by_list() -> None:
    patterns = load_patterns(REPO_ROOT.joinpath(LIST_REL).read_text())
    data = ["tests/guards/domain_except.toml", "tests/guards/boundary_modules.txt"]
    assert all(is_protected(path, patterns) for path in data)


def test_guard_code_is_protected_by_list() -> None:
    patterns = load_patterns(REPO_ROOT.joinpath(LIST_REL).read_text())
    code = [
        "tests/guard_scan.py",
        "tests/domain_except_support.py",
        "tests/payload_reads_support.py",
        "tests/test_payload_reads.py",
    ]
    assert all(is_protected(path, patterns) for path in code)
