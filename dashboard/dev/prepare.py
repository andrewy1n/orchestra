from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path

from dashboard.dev.errors import DashboardDevError
from dashboard.dev.fakes import write_fake_gh
from dashboard.dev.seeds import SERVED_AT, apply_seed, validate_seed
from dashboard.dev.store import (
    fake_bin,
    isolate_store_environment,
    project_root,
    seed_marker,
    store_path,
)
from orchestra.tools.cli_tool import CliTool
from orchestra.tools.errors import OrchestraError

PREPARE_TIMEOUT = 1800.0
LOCK_STAMP = ".orchestra-lock-sha256"


def worktree_root() -> Path:
    configured = os.environ.get("ORCHESTRA_DEV_WORKTREE")
    if configured:
        return Path(configured).resolve()
    return Path(__file__).resolve().parents[2]


def frontend_root(worktree: Path | None = None) -> Path:
    return (worktree or worktree_root()) / "dashboard" / "frontend"


def data_root() -> Path:
    configured = os.environ.get("ORCHESTRA_DEV_DATA")
    if not configured:
        raise DashboardDevError("ORCHESTRA_DEV_DATA is required")
    return Path(configured)


def current_seed() -> str:
    return os.environ.get("ORCHESTRA_DEV_SEED", "demo")


def prepare_api() -> None:
    isolate_store_environment()
    seed = validate_seed(current_seed())
    root = data_root()
    marker = seed_marker(root)
    project = project_root(root)
    if (
        marker.is_file()
        and marker.read_text(encoding="utf-8").strip() == seed
        and store_path(project).is_dir()
    ):
        write_fake_gh(fake_bin(root), SERVED_AT)
        return
    if project.exists():
        shutil.rmtree(project)
    project.mkdir(parents=True)
    apply_seed(project, seed)
    write_fake_gh(fake_bin(root), SERVED_AT)
    marker.write_text(seed + "\n", encoding="utf-8")


def prepare_frontend(*, build: bool) -> None:
    frontend = frontend_root()
    dist = frontend / "dist"
    try:
        if not frontend.is_dir():
            raise DashboardDevError(f"frontend is missing: {frontend}")
        _ensure_locked_dependencies(frontend)
        if build:
            _build_frontend(frontend)
    except (DashboardDevError, OrchestraError, OSError):
        if build:
            _empty_dir(dist)
        raise


def _ensure_locked_dependencies(frontend: Path) -> None:
    lockfile = frontend / "package-lock.json"
    if not lockfile.is_file():
        raise DashboardDevError(f"missing lockfile: {lockfile}")
    digest = hashlib.sha256(lockfile.read_bytes()).hexdigest()
    modules = frontend / "node_modules"
    stamp = modules / LOCK_STAMP
    vite = modules / ".bin" / "vite"
    if modules.is_symlink():
        if vite.exists():
            return
        raise DashboardDevError("frontend dependencies are missing")
    if modules.is_dir() and stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == digest:
        return
    _empty_dir(modules)
    result = CliTool(frontend, timeout=PREPARE_TIMEOUT, env=_npm_env()).capture_group(
        ["npm", "ci", "--no-audit", "--no-fund"]
    )
    if result.returncode != 0:
        if modules.exists() and not modules.is_symlink():
            _empty_dir(modules)
        detail = (result.stderr or result.stdout).strip()
        raise DashboardDevError(f"npm ci failed: {detail}")
    if not modules.is_dir():
        raise DashboardDevError("npm ci did not produce node_modules")
    stamp.write_text(digest + "\n", encoding="utf-8")


def _empty_dir(path: Path) -> None:
    """Remove the contents of `path` and keep the directory, which may be a sandbox root."""
    if not path.is_dir():
        return
    for child in path.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()


def _npm_env() -> dict[str, str]:
    env = dict(os.environ)
    scratch = os.environ.get("ORCHESTRA_DEV_TMP")
    if scratch:
        cache = Path(scratch) / "npm-cache"
        cache.mkdir(parents=True, exist_ok=True)
        env["npm_config_cache"] = str(cache)
        env["npm_config_update_notifier"] = "false"
    return env


def _build_frontend(frontend: Path) -> None:
    dist = frontend / "dist"
    result = CliTool(frontend, timeout=PREPARE_TIMEOUT, env=_npm_env()).capture_group(
        ["npm", "run", "build"]
    )
    if result.returncode != 0:
        _empty_dir(dist)
        detail = (result.stderr or result.stdout).strip()
        raise DashboardDevError(f"npm run build failed: {detail}")
    if not (dist / "index.html").is_file():
        _empty_dir(dist)
        raise DashboardDevError("frontend build did not produce dist/index.html")
