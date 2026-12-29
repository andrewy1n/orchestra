"""Write confinement for delivery-owned preview services."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping, Sequence
from importlib import metadata
from pathlib import Path

from orchestra.canon.project_config import DevConfig, is_string_mapping, load_toml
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
    return SandboxPolicy(tuple(writable), _service_env(worktree, root))


def wrap_service(argv: Sequence[str], policy: SandboxPolicy) -> list[str]:
    return confined_argv(argv, policy)


def merge_env(base: Mapping[str, str], policy: SandboxPolicy) -> dict[str, str]:
    return {**base, **policy.env}


def _service_env(worktree: Path, root: Path) -> dict[str, str]:
    cache = root / TMP_DIR / "cache"
    tmp = root / TMP_DIR
    return {
        "PYTHONDONTWRITEBYTECODE": "1",
        "TMPDIR": str(tmp),
        "TEMP": str(tmp),
        "TMP": str(tmp),
        "XDG_CACHE_HOME": str(cache),
        "UV_CACHE_DIR": str(cache / "uv"),
        "npm_config_cache": str(cache / "npm"),
        "npm_config_update_notifier": "false",
        **_python_env(worktree),
    }


def _python_env(worktree: Path) -> dict[str, str]:
    venv = worktree / ".venv"
    if venv.is_dir():
        return {"UV_PROJECT_ENVIRONMENT": str(venv), "UV_NO_SYNC": "1"}
    if sys.prefix == sys.base_prefix or not _shares_project(worktree):
        return {}
    return {
        "UV_PROJECT_ENVIRONMENT": sys.prefix,
        "UV_NO_SYNC": "1",
        "PYTHONPATH": os.pathsep.join(
            filter(None, (str(worktree), os.environ.get("PYTHONPATH", "")))
        ),
    }


def _shares_project(worktree: Path) -> bool:
    manifest = worktree / "pyproject.toml"
    if not manifest.is_file():
        return False
    loaded = load_toml(manifest.read_text(encoding="utf-8"))
    project = loaded.get("project") if is_string_mapping(loaded) else None
    name = project.get("name") if is_string_mapping(project) else None
    if not isinstance(name, str):
        return False
    return any(metadata.distributions(name=name))


def _ignored(git: Git, worktree: Path, path: Path) -> bool:
    resolved = path.resolve()
    root = worktree.resolve()
    if not resolved.is_relative_to(root):
        return False
    result = git.run("check-ignore", "-q", str(resolved.relative_to(root)))
    return result.returncode == 0
