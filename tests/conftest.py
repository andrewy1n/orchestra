"""Shared fixtures for the orchestra test suite.

The cli fixture calls Canon's entry point in process against temporary git
repositories. Use run_cli for tests that need a fresh process.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

os.environ.setdefault("TEXTUAL_ANIMATIONS", "none")
os.environ.pop("ORCHESTRA_JOB", None)
os.environ["ORCHESTRA_HOOK_SERVER"] = "off"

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

TESTS_DIR = Path(__file__).resolve().parent
REPO_ROOT = TESTS_DIR.parent
# Package-qualified collection keeps tests.packaging distinct from packaging.
if __name__ == "tests.conftest":
    sys.path.append(str(TESTS_DIR))
    sys.modules.setdefault("conftest", sys.modules[__name__])

CANON_CMD = [sys.executable, "-m", "orchestra.canon"]
SCHEMA_FILES = (
    REPO_ROOT / "orchestra" / "score" / "schemas" / "score.json",
    REPO_ROOT / "orchestra" / "conductor" / "schemas" / "conductor.json",
    REPO_ROOT / "orchestra" / "tuner" / "schemas" / "tuner.json",
    REPO_ROOT / "orchestra" / "composer" / "schemas" / "composer.json",
)


def _configure_environment() -> None:
    paths = [str(REPO_ROOT)]
    existing = os.environ.get("PYTHONPATH", "")
    if existing:
        paths.append(existing)
    os.environ["PYTHONPATH"] = os.pathsep.join(dict.fromkeys(paths))
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    os.environ.setdefault("CANON_SCHEMA_PATH", os.pathsep.join(str(f) for f in SCHEMA_FILES))
    shim_dir = Path(tempfile.mkdtemp(prefix="canon-shim-"))
    os.environ["ORCHESTRA_VERIFICATION_LOCK_DIR"] = str(shim_dir / "verification")
    os.environ.pop("ORCHESTRA_VERIFICATION_OWNER", None)
    shim = shim_dir / "canon"
    shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" -m orchestra.canon "$@"\n')
    shim.chmod(shim.stat().st_mode | stat.S_IXUSR)
    os.environ["PATH"] = f"{shim_dir}{os.pathsep}{os.environ.get('PATH', '')}"
    _SHIM_DIRS.append(shim_dir)


_SHIM_DIRS: list[Path] = []


def pytest_configure(config):
    _configure_environment()


def pytest_unconfigure(config):
    for directory in _SHIM_DIRS:
        shutil.rmtree(directory, ignore_errors=True)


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


@pytest.fixture(autouse=True)
def _disable_ci_for_partial_type_probes(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Partial temporary projects omit baseline entries present in the full repo."""
    if request.node.path.name == "test_strict_canon.py":
        monkeypatch.delenv("CI", raising=False)
        monkeypatch.delenv("GITHUB_ACTIONS", raising=False)


@pytest.fixture(scope="session", autouse=True)
def _preimport_tuner_binding():
    """Let binding capture the real run_verdict before any test patches it."""
    import orchestra.tuner.evidence.binding  # noqa: F401


def run_cli(
    *args: str, root: Path | None = None, cwd: Path | None = None
) -> subprocess.CompletedProcess:
    cmd = list(CANON_CMD)
    if root is not None:
        cmd.extend(["--root", str(root)])
    cmd.extend(args)
    return subprocess.run(cmd, capture_output=True, text=True, cwd=str(cwd or REPO_ROOT))


def _fixture_cli(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    from orchestra.canon.cli import main

    argv = ["--root", str(root), *args]
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = main(argv)
        except SystemExit as exc:
            if not isinstance(exc.code, int):
                raise
            code = exc.code
    return subprocess.CompletedProcess([*CANON_CMD, *argv], code, out.getvalue(), err.getvalue())


def git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)


def make_git_repo() -> Path:
    root = Path(tempfile.mkdtemp(prefix="orchestra-test-"))
    git(root, "init", "-q")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "test")
    git(root, "commit", "--allow-empty", "-qm", "init")
    return root


SCHEMAS = "score,conductor,tuner,composer"


def write_config(store: Path) -> Path:
    """A minimal canon store marker, with no schemas."""
    store.mkdir(parents=True, exist_ok=True)
    (store / "config.json").write_text(
        json.dumps({"format": "canon/1", "schemas": {}, "settings": {}})
    )
    return store


def resolve_contract(root: Path | None = None) -> dict:
    import helpers as h

    return {"records": list(h.schema_defs().values())}


def build_store(drop: frozenset[str] | set[str] = frozenset()) -> Path:
    """A git repo with a canon store; `drop` names unqualified types left out of the schemas."""
    root = make_git_repo()
    env = dict(os.environ)
    if drop:
        trimmed = Path(tempfile.mkdtemp(prefix="canon-trimmed-"))
        paths = []
        for source in os.environ["CANON_SCHEMA_PATH"].split(os.pathsep):
            module = json.loads(Path(source).read_text())
            module["types"] = {k: v for k, v in module["types"].items() if k not in drop}
            retired = module.get("retired_types")
            if isinstance(retired, list):
                module["retired_types"] = [name for name in retired if name not in drop]
            target = trimmed / Path(source).name
            target.write_text(json.dumps(module))
            paths.append(str(target))
        env["CANON_SCHEMA_PATH"] = os.pathsep.join(paths)
    init_result = subprocess.run(
        [*CANON_CMD, "--root", str(root), "init", "--schemas", SCHEMAS],
        capture_output=True,
        text=True,
        env=env,
    )
    assert init_result.returncode == 0, init_result.stdout + init_result.stderr
    return root


def copy_store(template: Path) -> Path:
    root = Path(tempfile.mkdtemp(prefix="orchestra-test-"))
    shutil.copytree(template, root, symlinks=True, dirs_exist_ok=True)
    return root


@pytest.fixture(scope="session")
def store_template():
    root = build_store()
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture(scope="session")
def resolved_contract():
    """The record type definitions of the schema modules, in the legacy contract shape."""
    import helpers as h

    return {"records": list(h.schema_defs().values())}


_STAMPED: dict = {}


def stamped_store(store: Path, name: str, build):
    """Replace `store` with a copy of one seeded once per session by build(root, cli, defs); return build's result."""
    if name not in _STAMPED:
        import helpers as h

        root = build_store()

        def cli(*args: str) -> subprocess.CompletedProcess[str]:
            return _fixture_cli(root, *args)

        _STAMPED[name] = (root, build(root, cli, h.schema_defs()))
    root, extra = _STAMPED[name]
    shutil.rmtree(store)
    shutil.copytree(root, store, symlinks=True)
    return extra


@pytest.fixture(scope="session", autouse=True)
def _drop_stamped_stores():
    yield
    for root, _ in _STAMPED.values():
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture()
def store(store_template):
    """A fresh, disposable, git-backed artifact store copied from one built once per session."""
    root = copy_store(store_template)
    yield root
    shutil.rmtree(root, ignore_errors=True)


@pytest.fixture()
def cli(store):
    """Bound CLI runner for the `store` fixture's root."""

    def _run(*args: str) -> subprocess.CompletedProcess[str]:
        return _fixture_cli(store, *args)

    return _run
