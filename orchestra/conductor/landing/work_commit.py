"""What a work commit takes from a worktree: the code and the versioned store metadata."""

from __future__ import annotations

from orchestra.tools.git import Git

_STORE = ".canon"
_VERSIONED = (f"{_STORE}/config.json", f"{_STORE}/schemas")
_OUTSIDE_STORE = ("--", ".", f":!{_STORE}")


def is_unversioned_store_path(path: str) -> bool:
    versioned = any(path == root or path.startswith(f"{root}/") for root in _VERSIONED)
    return path.startswith(f"{_STORE}/") and not versioned


def staged_store_paths(git: Git) -> list[str]:
    """Staged store files that a work commit must not take."""
    others = (f":!{path}" for path in _VERSIONED)
    listed = git.text("diff", "--cached", "--name-only", "-z", "--", _STORE, *others)
    return [path for path in listed.split("\0") if path]


def has_work(git: Git) -> bool:
    return bool(
        git.text("status", "--porcelain", *_OUTSIDE_STORE)
        or git.text("status", "--porcelain", "--", *_VERSIONED)
    )


def stage_work(git: Git) -> str:
    """Stage the work; return why git refused, else an empty string."""
    added = git.run("add", "-A", *_OUTSIDE_STORE)
    if added.returncode == 0:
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
            added = git.run("add", "-A", "--", *metadata)
    if added.returncode == 0:
        return ""
    return f"git add failed: {added.stderr.strip() or added.stdout.strip()}"
