"""Write confinement for delivery-owned preview services."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping, Sequence
from importlib import metadata
from pathlib import Path

from orchestra.conductor.dev.paths import service_cwd
from orchestra.conductor.dev.store import DATA_DIR, TMP_DIR
from orchestra.config.project_config import DevConfig, is_string_mapping, load_toml
from orchestra.tools.git import Git
from orchestra.tools.sandbox import (
    SandboxError,
    SandboxPolicy,
    confined_argv,
    pin_directories,
    probe_sandbox,
)

_BUILD_OUTPUTS = ("node_modules", "dist", ".vite")


class ConfineError(SandboxError):
    """Required service confinement is unavailable."""


def require_sandbox() -> None:
    probe = probe_sandbox()
    if not probe.available:
        raise ConfineError(probe.reason or "OS sandbox is unavailable")


def approved_outputs(worktree: Path, config: DevConfig) -> tuple[str, ...]:
    """Return the worktree build outputs a confined service may write."""
    git = Git(worktree)
    found: list[str] = []
    for service in config.services.values():
        for name in _BUILD_OUTPUTS:
            relative = Path(service.cwd) / name
            candidate = _checked_path(worktree, relative)
            if candidate.exists() or _ignored(git, worktree, candidate):
                found.append(relative.as_posix())
    if _checked_path(worktree, Path(".venv")).exists():
        found.append(".venv")
    return tuple(dict.fromkeys(found))


def capture_outputs(worktree: Path, config: DevConfig) -> tuple[tuple[str, ...], str]:
    """Return the approved outputs, or the reason none can be approved."""
    candidates = [
        Path(service.cwd) / name for service in config.services.values() for name in _BUILD_OUTPUTS
    ]
    for relative in (*candidates, Path(".venv")):
        problem = _path_problem(worktree, relative)
        if problem:
            return (), problem
    return approved_outputs(worktree, config), ""


def service_policy(
    worktree: Path, root: Path, config: DevConfig, outputs: Sequence[str] | None = None
) -> SandboxPolicy:
    require_sandbox()
    writable: list[Path] = []
    for relative in (Path(DATA_DIR), Path(TMP_DIR), Path(TMP_DIR) / "cache"):
        writable.append(_writable_root(root, relative, create=True))
    allowed = {
        (Path(service.cwd) / name).as_posix()
        for service in config.services.values()
        for name in _BUILD_OUTPUTS
    }
    for service in config.services.values():
        _checked_path(worktree, Path(service.cwd))
        service_cwd(worktree, service.cwd)
    for output in approved_outputs(worktree, config) if outputs is None else outputs:
        if output == ".venv":
            writable.append(_writable_root(worktree, Path(output), create=False))
        elif output in allowed:
            writable.append(_writable_root(worktree, Path(output), create=True))
        else:
            raise ConfineError(f"unapproved sandbox output: {output}")
    paths = tuple(dict.fromkeys(writable))
    try:
        pins = pin_directories(paths) if sys.platform.startswith("linux") else {}
    except SandboxError as error:
        raise ConfineError(str(error)) from error
    return SandboxPolicy(paths, _service_env(worktree, root), pins=pins)


def check_service_roots(worktree: Path, config: DevConfig) -> None:
    for service in config.services.values():
        for name in _BUILD_OUTPUTS:
            _checked_path(worktree, Path(service.cwd) / name)
    _checked_path(worktree, Path(".venv"))


def _path_problem(base: Path, relative: Path) -> str:
    if relative.is_absolute() or ".." in relative.parts:
        return f"sandbox path escapes {base}: {relative}"
    if base.is_symlink():
        return f"refusing a symlinked sandbox path: {base}"
    current = base.resolve()
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            return f"refusing a symlinked sandbox path: {current}"
    return ""


def _checked_path(base: Path, relative: Path) -> Path:
    problem = _path_problem(base, relative)
    if problem:
        raise ConfineError(problem)
    return base.resolve() / relative


def _writable_root(base: Path, relative: Path, *, create: bool) -> Path:
    path = _checked_path(base, relative)
    if create:
        path.mkdir(parents=True, exist_ok=True)
        path = _checked_path(base, relative)
    resolved = path.resolve()
    if not path.is_dir() or resolved != path or resolved == base.resolve():
        raise ConfineError(f"sandbox writable path is not a directory inside {base}: {path}")
    return resolved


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
    result = git.run("check-ignore", "-q", "--", f"{resolved.relative_to(root).as_posix()}/")
    return result.returncode == 0
