"""Detached worktrees for replaying checks against the base revision."""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from orchestra.tools import Git


@contextmanager
def detached_worktree(root: Path, revision: str) -> Generator[Path]:
    git = Git(root)
    parent = Path(tempfile.mkdtemp(prefix="orchestra-meta-"))
    path = parent / "wt"
    try:
        git.add_detached_worktree(path, revision)
        yield path
    finally:
        git.run("worktree", "remove", "--force", str(path))
        shutil.rmtree(parent, ignore_errors=True)
        git.run("worktree", "prune")


@contextmanager
def base_worktree(root: Path, base: str, head: str = "HEAD") -> Generator[Path]:
    fork = Git(root).merge_base(base, head)
    with detached_worktree(root, fork) as path:
        yield path


def reset_worktree(path: Path) -> None:
    git = Git(path)
    git.run("checkout", "--", ".")
    git.run("clean", "-fd")


def reverse_apply(path: Path, patch: str) -> bool:
    return Git(path).run("apply", "-R", "--unidiff-zero", input=patch).returncode == 0
