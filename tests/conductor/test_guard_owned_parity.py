from __future__ import annotations

import ast
from pathlib import Path

from orchestra.conductor.verification.review.path_match import is_protected, load_patterns
from orchestra.conductor.verification.review.protected_paths import (
    ALWAYS_HUMAN_PATHS,
    GUARD_OWNED_PATHS,
)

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


def _hook_always_human(relative: str) -> frozenset[str]:
    tree = ast.parse(REPO_ROOT.joinpath(relative).read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "ALWAYS_HUMAN" for target in node.targets
        ):
            call = node.value
            assert isinstance(call, ast.Call)
            return frozenset(ast.literal_eval(call.args[0]))
    raise AssertionError(f"{relative} has no ALWAYS_HUMAN constant")


def test_pre_commit_hook_hardcodes_the_always_human_paths() -> None:
    assert _hook_always_human(".githooks/pre-commit") == ALWAYS_HUMAN_PATHS


def test_edit_hook_hardcodes_the_always_human_paths() -> None:
    assert _hook_always_human(".claude/hooks/gate_file_guard.py") == ALWAYS_HUMAN_PATHS
