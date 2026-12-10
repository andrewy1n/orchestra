"""What a work commit takes from a worktree: the code and the versioned store metadata."""

from __future__ import annotations

from orchestra.tools.git import Git

_STORE = ".canon"
_VERSIONED = (f"{_STORE}/config.json", f"{_STORE}/schemas")
_OUTSIDE_STORE = ("--", ".", f":!{_STORE}")


def staged_store_paths(git: Git) -> list[str]:
    """Staged store files that a work commit must not take."""
    others = (f":!{path}" for path in _VERSIONED)
    return git.text("diff", "--cached", "--name-only", "--", _STORE, *others).splitlines()


def has_work(git: Git) -> bool:
    return bool(
        git.text("status", "--porcelain", *_OUTSIDE_STORE)
        or git.text("status", "--porcelain", "--", *_VERSIONED)
    )


def stage_work(git: Git) -> None:
    git.text("add", "-A", *_OUTSIDE_STORE)
    listed = git.text(
        "ls-files",
        "-z",
        "--modified",
        "--others",
        "--deleted",
        "--exclude-standard",
        "--",
        *_VERSIONED,
    )
    if metadata := sorted({path for path in listed.split("\0") if path}):
        git.text("add", "-A", "--", *metadata)
