from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.conductor.verification.review.path_match import is_protected, load_patterns
from orchestra.conductor.verification.review.trust_surface import changed_trust_surface_paths
from orchestra.tools import Git

SEEDED_LIST = """\
# seeded list

secrets.env
vault/**
tests/test_*_guard.py
cfg/a?c.toml
"""

PATHS = [
    ("secrets.env", True),
    ("other/secrets.env", False),
    ("vault/key", True),
    ("vault/deep/er/key", True),
    ("vaultx/key", False),
    ("tests/test_lint_guard.py", True),
    ("tests/test_sub/lint_guard.py", False),
    ("tests/test_lint.py", False),
    ("cfg/abc.toml", True),
    ("cfg/abbc.toml", False),
    ("cfg/a/c.toml", False),
    ("cfg/sub/abc.toml", False),
]


@pytest.mark.parametrize(("path", "expected"), PATHS)
def test_path_match_globs(path: str, expected: bool) -> None:
    patterns = load_patterns(SEEDED_LIST)
    assert is_protected(path, patterns) is expected


def test_trust_surface_uses_same_glob_semantics(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(
        '[verify.unit]\nrunner = ["pytest", "{tests}", "--junitxml={report}"]\n'
        '[verification.trust_surface]\npaths = ["secrets.env", "vault/**", "cfg/a?c.toml"]\n',
        encoding="utf-8",
    )
    git = Git(tmp_path)
    git.text("init", "-q", "-b", "main")
    git.text("config", "user.email", "t@example.com")
    git.text("config", "user.name", "t")
    git.text("add", "orchestra.toml")
    git.text("commit", "-qm", "Seed policy")
    base = git.head()

    for path, _ in PATHS:
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x\n", encoding="utf-8")
    git.text("add", "-A")
    git.text("commit", "-qm", "Touch candidate paths")

    flagged = changed_trust_surface_paths(tmp_path, base=base, phase_head=git.head())
    assert flagged == ["cfg/abc.toml", "secrets.env", "vault/deep/er/key", "vault/key"]
