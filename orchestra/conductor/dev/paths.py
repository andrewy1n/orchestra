from __future__ import annotations

import hashlib
import os
from pathlib import Path

from orchestra.tools.errors import OrchestraError, ToolError
from orchestra.tools.git import Git


class PathError(OrchestraError, ValueError):
    """A worktree or runtime path cannot be resolved."""


def resolve_worktree(cwd: Path) -> Path:
    git = Git(cwd)
    try:
        root = git.find_root()
    except ToolError as error:
        raise PathError(f"cannot resolve the worktree: {error}") from error
    if root is None:
        raise PathError(f"not a git worktree: {cwd}")
    return root.resolve()


def environment_id(worktree: Path) -> str:
    digest = hashlib.sha256(str(worktree.resolve()).encode("utf-8")).hexdigest()
    return digest[:16]


def state_root() -> Path:
    configured = os.environ.get("XDG_STATE_HOME")
    base = Path(configured) if configured else Path.home() / ".local" / "state"
    return base / "orchestra" / "dev"


def environment_dir(worktree: Path) -> Path:
    return state_root() / environment_id(worktree)


def ensure_private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def inspect_service_cwd(worktree: Path, relative: str) -> tuple[Path | None, str]:
    target = (worktree / relative).resolve()
    if not target.is_relative_to(worktree.resolve()):
        return None, f"service cwd escapes the worktree: {relative}"
    if not target.is_dir():
        return None, f"service cwd is not a directory: {relative}"
    return target, ""


def service_cwd(worktree: Path, relative: str) -> Path:
    target, error = inspect_service_cwd(worktree, relative)
    if target is None:
        raise PathError(error)
    return target
