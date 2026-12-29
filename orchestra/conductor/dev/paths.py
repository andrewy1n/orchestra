from __future__ import annotations

import hashlib
import os
import stat
from dataclasses import dataclass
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


@dataclass(frozen=True)
class AssignedWorktree:
    """A worktree captured before an untrusted job could change its git metadata."""

    path: Path
    device: int
    inode: int

    @classmethod
    def capture(cls, cwd: Path) -> AssignedWorktree:
        path = resolve_worktree(cwd)
        found = os.lstat(path)
        return cls(path, found.st_dev, found.st_ino)

    def verify(self) -> Path:
        try:
            found = os.lstat(self.path)
        except OSError as error:
            raise PathError(f"assigned worktree is unavailable: {self.path}") from error
        if (
            not stat.S_ISDIR(found.st_mode)
            or (found.st_dev, found.st_ino) != (self.device, self.inode)
            or self.path.resolve() != self.path
        ):
            raise PathError(f"assigned worktree was replaced: {self.path}")
        return self.path


def environment_id(worktree: Path) -> str:
    digest = hashlib.sha256(str(worktree).encode("utf-8")).hexdigest()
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
