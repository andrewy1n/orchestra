"""Shared fixtures: disposable git repos with a canon store (score, conductor, tuner)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("TEXTUAL_ANIMATIONS", "none")
os.environ.pop("ORCHESTRA_JOB", None)

_REAL_HOME = Path(os.environ["HOME"]) if os.environ.get("HOME") else Path.home()
_REAL_CONFIG = _REAL_HOME / ".canon" / "config.toml"
_TOOL_HOME_VARS: tuple[tuple[str, Path], ...] = (
    ("CARGO_HOME", Path(".cargo")),
    ("RUSTUP_HOME", Path(".rustup")),
    ("UV_CACHE_DIR", Path(".cache") / "uv"),
    ("NPM_CONFIG_CACHE", Path(".npm")),
    ("GOPATH", Path("go")),
    ("GOMODCACHE", Path("go") / "pkg" / "mod"),
    ("GOCACHE", Path(".cache") / "go-build"),
)


def _real_config_bytes() -> bytes | None:
    try:
        return _REAL_CONFIG.read_bytes()
    except FileNotFoundError:
        return None


_REAL_CONFIG_BYTES = _real_config_bytes()


@pytest.fixture(scope="session")
def real_home() -> Path:
    return _REAL_HOME


def _pin_real_tool_homes() -> dict[str, str | None]:
    previous: dict[str, str | None] = {}
    cache_root = (
        Path(os.environ["XDG_CACHE_HOME"])
        if os.environ.get("XDG_CACHE_HOME")
        else _REAL_HOME / ".cache"
    )
    for name, relative in _TOOL_HOME_VARS:
        previous[name] = os.environ.get(name)
        if previous[name] is not None:
            continue
        if name == "UV_CACHE_DIR":
            os.environ[name] = str(cache_root / "uv")
        elif name == "GOCACHE":
            os.environ[name] = str(cache_root / "go-build")
        else:
            os.environ[name] = str(_REAL_HOME / relative)
    return previous


def _restore_tool_homes(previous: dict[str, str | None]) -> None:
    for name, value in previous.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


@pytest.fixture(scope="session", autouse=True)
def _isolate_home(tmp_path_factory: pytest.TempPathFactory) -> object:
    home = tmp_path_factory.mktemp("session-home")
    previous_home = os.environ.get("HOME")
    previous_tools = _pin_real_tool_homes()
    os.environ["HOME"] = str(home)
    yield home
    if previous_home is None:
        os.environ.pop("HOME", None)
    else:
        os.environ["HOME"] = previous_home
    _restore_tool_homes(previous_tools)
    if _real_config_bytes() != _REAL_CONFIG_BYTES:
        raise AssertionError(f"real config changed: {_REAL_CONFIG}")


@pytest.fixture(autouse=True)
def _assert_real_home_config() -> object:
    yield
    if _real_config_bytes() != _REAL_CONFIG_BYTES:
        raise AssertionError(f"real config changed: {_REAL_CONFIG}")


TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parents[1]
SCHEMA_FILES = (
    REPO_ROOT / "orchestra" / "score" / "schemas" / "score.json",
    REPO_ROOT / "orchestra" / "conductor" / "schemas" / "conductor.json",
    REPO_ROOT / "orchestra" / "tuner" / "schemas" / "tuner.json",
    REPO_ROOT / "orchestra" / "composer" / "schemas" / "composer.json",
)


def pytest_configure(config):
    root = str(REPO_ROOT)
    paths = [p for p in os.environ.get("PYTHONPATH", "").split(os.pathsep) if p]
    if root not in paths:
        os.environ["PYTHONPATH"] = os.pathsep.join([root, *paths])
    if root not in sys.path:
        sys.path.insert(0, root)
    os.environ.setdefault("CANON_SCHEMA_PATH", os.pathsep.join(str(f) for f in SCHEMA_FILES))


def run_cli(
    *args: str, root: Path | None = None, cwd: Path | None = None
) -> subprocess.CompletedProcess:
    cmd = [sys.executable, "-m", "orchestra.canon"]
    if root is not None:
        cmd.extend(["--root", str(root)])
    cmd.extend(args)
    return subprocess.run(cmd, capture_output=True, text=True, cwd=str(cwd or REPO_ROOT))


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)


def make_git_repo() -> Path:
    root = Path(tempfile.mkdtemp(prefix="tuner-test-"))
    git(root, "init", "-q")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "test")
    git(root, "commit", "--allow-empty", "-qm", "init")
    return root


def build_store() -> Path:
    root = make_git_repo()
    init_result = run_cli("init", "--schemas", "score,conductor,tuner", root=root)
    assert init_result.returncode == 0, init_result.stdout + init_result.stderr
    return root


def copy_store(template: Path) -> Path:
    root = Path(tempfile.mkdtemp(prefix="tuner-test-"))
    shutil.copytree(template, root, symlinks=True, dirs_exist_ok=True)
    return root


@pytest.fixture(scope="session")
def store_template():
    root = build_store()
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture()
def store(store_template):
    """A fresh, disposable, git-backed canon store copied from one built once per session."""
    root = copy_store(store_template)
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture()
def cli(store):
    def _run(*args: str) -> subprocess.CompletedProcess:
        return run_cli(*args, root=store)

    return _run
