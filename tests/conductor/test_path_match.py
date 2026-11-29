from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from orchestra.conductor.verification.review.protected_paths import changed_protected_paths
from orchestra.tools import Git

REPO_ROOT = Path(__file__).resolve().parents[2]
HOOK_REL = Path(".claude/hooks/gate_file_guard.py")
MATCHER_REL = Path("orchestra/conductor/verification/review/path_match.py")
LIST_REL = ".claude/gate-protected-paths.txt"

SEEDED_LIST = """\
# seeded list

secrets.env
vault/**
tests/test_*_guard.py
cfg/a?c.toml
"""

PATHS = [
    "secrets.env",
    "other/secrets.env",
    "vault/key",
    "vault/deep/er/key",
    "vaultx/key",
    "tests/test_lint_guard.py",
    "tests/test_sub/lint_guard.py",
    "tests/test_lint.py",
    "cfg/abc.toml",
    "cfg/abbc.toml",
    "cfg/a/c.toml",
    "cfg/sub/abc.toml",
]


@pytest.fixture
def seeded_repo(tmp_path: Path) -> Path:
    for rel in (HOOK_REL, MATCHER_REL):
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO_ROOT / rel, target)
    (tmp_path / LIST_REL).write_text(SEEDED_LIST)
    (tmp_path / ".githooks").mkdir()
    (tmp_path / ".githooks" / "pre-commit").write_text("#!/bin/sh\n")
    git = Git(tmp_path)
    git.text("init", "-q", "-b", "main")
    git.text("config", "core.hooksPath", ".githooks")
    git.text("config", "user.email", "t@example.com")
    git.text("config", "user.name", "t")
    git.text("add", LIST_REL)
    git.text("commit", "-qm", "Seed list")
    return tmp_path


def hook_denies(root: Path, path: str) -> bool:
    payload = {
        "hook_event_name": "PreToolUse",
        "tool_name": "Write",
        "tool_input": {"file_path": path},
    }
    result = subprocess.run(
        [sys.executable, str(root / HOOK_REL)],
        input=json.dumps(payload),
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    if not result.stdout.strip():
        return False
    return json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"] == "deny"


def review_flags(root: Path, path: str) -> bool:
    git = Git(root)
    base = git.head()
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("x\n")
    git.text("add", path)
    git.text("commit", "-qm", "Change path")
    return changed_protected_paths(root, base=base, phase_head=git.head()) == [path]


@pytest.mark.parametrize("path", PATHS)
def test_both_matchers_agree(seeded_repo: Path, path: str) -> None:
    assert hook_denies(seeded_repo, path) == review_flags(seeded_repo, path)
