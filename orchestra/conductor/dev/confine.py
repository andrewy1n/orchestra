"""Write confinement for delivery-owned preview services."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from orchestra.canon.project_config import DevConfig
from orchestra.conductor.dev.paths import service_cwd
from orchestra.conductor.dev.store import DATA_DIR, TMP_DIR
from orchestra.tools.git import Git
from orchestra.tools.sandbox import SandboxError, SandboxPolicy, confined_argv, probe_sandbox

_BUILD_OUTPUTS = ("node_modules", "dist", ".vite")


class ConfineError(SandboxError):
    """Required service confinement is unavailable."""


def require_sandbox() -> None:
    probe = probe_sandbox()
    if not probe.available:
        raise ConfineError(probe.reason or "OS sandbox is unavailable")


def service_policy(worktree: Path, root: Path, config: DevConfig) -> SandboxPolicy:
    require_sandbox()
    writable: list[Path] = []
    for path in (root / DATA_DIR, root / TMP_DIR, root / TMP_DIR / "cache"):
        path.mkdir(parents=True, exist_ok=True)
        writable.append(path)
    git = Git(worktree)
    for service in config.services.values():
        cwd = service_cwd(worktree, service.cwd)
        for name in _BUILD_OUTPUTS:
            candidate = cwd / name
            if candidate.exists() or _ignored(git, worktree, candidate):
                candidate.mkdir(parents=True, exist_ok=True)
                writable.append(candidate)
    venv = worktree / ".venv"
    if venv.exists():
        writable.append(venv)
    return SandboxPolicy(tuple(writable), _service_env(root))


def wrap_service(argv: Sequence[str], policy: SandboxPolicy) -> list[str]:
    return confined_argv(argv, policy)


def merge_env(base: Mapping[str, str], policy: SandboxPolicy) -> dict[str, str]:
    return {**base, **policy.env}


def _service_env(root: Path) -> dict[str, str]:
    cache = root / TMP_DIR / "cache"
    tmp = root / TMP_DIR
    return {
        "PYTHONDONTWRITEBYTECODE": "1",
        "TMPDIR": str(tmp),
        "TEMP": str(tmp),
        "TMP": str(tmp),
        "XDG_CACHE_HOME": str(cache),
    }


def _ignored(git: Git, worktree: Path, path: Path) -> bool:
    resolved = path.resolve()
    root = worktree.resolve()
    if not resolved.is_relative_to(root):
        return False
    result = git.run("check-ignore", "-q", str(resolved.relative_to(root)))
    return result.returncode == 0
