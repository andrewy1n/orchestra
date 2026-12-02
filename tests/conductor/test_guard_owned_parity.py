from __future__ import annotations

import importlib.util
from importlib.machinery import SourceFileLoader
from pathlib import Path
from types import ModuleType

from orchestra.conductor.verification.review.path_match import is_protected, load_patterns
from orchestra.conductor.verification.review.protected_paths import GUARD_OWNED_PATHS

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOK = REPO_ROOT / ".githooks" / "pre-commit"
LIST_REL = ".claude/gate-protected-paths.txt"


def load_hook() -> ModuleType:
    loader = SourceFileLoader("pre_commit_hook", str(HOOK))
    spec = importlib.util.spec_from_loader("pre_commit_hook", loader)
    assert spec
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def test_guard_owned_set_matches_review_scan() -> None:
    assert load_hook().GUARD_OWNED == GUARD_OWNED_PATHS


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
