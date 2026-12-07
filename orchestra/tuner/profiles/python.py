from __future__ import annotations

import configparser
import sys
from collections.abc import Mapping
from typing import TypeGuard

from orchestra.tuner.profiles.contract import (
    CheckKind,
    Detection,
    FirstLevel,
    ProfileError,
    ProposedCheck,
    Repository,
    Setup,
    Skip,
    join,
)

_LOCKFILES = {"uv.lock": "uv", "poetry.lock": "poetry"}
_PYTEST_ARGS = ("-m", "pytest", "-o", "junit_family=xunit1", "{tests}", "--junitxml={report}")
_MYPY_TARGET_KEYS = ("files", "packages", "modules")
_POETRY_INSTALL = "poetry install --no-interaction"


class PythonDetector:
    markers: tuple[str, ...] = ("pyproject.toml", "setup.py", "setup.cfg", "requirements.txt")

    def detect(self, repository: Repository, directories: tuple[str, ...]) -> Detection:
        checks = tuple(
            check
            for directory in directories
            for check in _checks(repository, directory, directories)
        )
        installs = dict.fromkeys(c.setup_dir for c in checks if c.setup_dir is not None)
        setups = tuple(Setup("python", d, _POETRY_INSTALL, _POETRY_INSTALL) for d in installs)
        skipped = [
            Skip(directory, "python: pytest is configured but no test file is found")
            for directory in directories
            if _configures_pytest(repository, directory)
            and not _has_tests(repository, directory, directories)
        ]
        unit_runner = _unit_runner(repository, directories)
        if unit_runner is None:
            skipped.append(_no_runner(directories))
        return Detection(checks, setups, tuple(skipped), unit_runner)


def _checks(
    repository: Repository, directory: str, directories: tuple[str, ...]
) -> list[ProposedCheck]:
    tools = _tool_tables(repository, directory)
    setup_cfg = _ini(repository, directory, "setup.cfg")
    lock = repository.nearest(directory, tuple(_LOCKFILES))
    prefix = f"{_LOCKFILES[lock[1]]} run " if lock else ""
    setup_dir = lock[0] if lock and _LOCKFILES[lock[1]] == "poetry" else None
    found: list[ProposedCheck] = []

    def add(name: str, level: FirstLevel, command: str, kind: CheckKind = "static") -> None:
        found.append(
            ProposedCheck("python", name, directory, kind, prefix + command, level, setup_dir)
        )

    if "ruff" in tools or any(repository.has(directory, n) for n in ("ruff.toml", ".ruff.toml")):
        add("ruff-check", "commit", "ruff check .")
        add("ruff-format", "commit", "ruff format --check .")
    if "basedpyright" in tools:
        add("basedpyright", "task-close", "basedpyright")
    elif "pyright" in tools or repository.has(directory, "pyrightconfig.json"):
        add("pyright", "task-close", "pyright")
    mypy = _mypy_settings(repository, directory, tools, setup_cfg)
    if mypy is not None:
        targeted = any(key in mypy for key in _MYPY_TARGET_KEYS)
        add("mypy", "task-close", "mypy" if targeted else "mypy .")
    if _has_tests(repository, directory, directories):
        add("pytest", "phase-verify", "pytest", "dynamic")
    return found


def _is_table(value: object) -> TypeGuard[Mapping[str, object]]:
    return isinstance(value, dict)


def _tool_tables(repository: Repository, directory: str) -> Mapping[str, object]:
    if not repository.has(directory, "pyproject.toml"):
        return {}
    if sys.version_info >= (3, 11):
        import tomllib
    else:
        import tomli as tomllib
    try:
        data: object = tomllib.loads(repository.read(directory, "pyproject.toml"))
    except ValueError as error:
        path = join(directory, "pyproject.toml")
        raise ProfileError(f"invalid TOML in {path}: {error}") from error
    tools = data.get("tool") if _is_table(data) else None
    return tools if _is_table(tools) else {}


def _ini(repository: Repository, directory: str, name: str) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None)
    if repository.has(directory, name):
        try:
            parser.read_string(repository.read(directory, name))
        except configparser.Error as error:
            raise ProfileError(f"invalid config in {join(directory, name)}: {error}") from error
    return parser


def _mypy_settings(
    repository: Repository,
    directory: str,
    tools: Mapping[str, object],
    setup_cfg: configparser.ConfigParser,
) -> frozenset[str] | None:
    for name in ("mypy.ini", ".mypy.ini"):
        if repository.has(directory, name):
            parser = _ini(repository, directory, name)
            return frozenset(parser["mypy"]) if parser.has_section("mypy") else frozenset()
    table = tools.get("mypy")
    if _is_table(table):
        return frozenset(table)
    return frozenset(setup_cfg["mypy"]) if setup_cfg.has_section("mypy") else None


def _configures_pytest(repository: Repository, directory: str) -> bool:
    return "pytest" in _tool_tables(repository, directory) or repository.has(
        directory, "pytest.ini"
    )


def _has_tests(repository: Repository, directory: str, directories: tuple[str, ...]) -> bool:
    prefix = f"{directory}/" if directory else ""
    nested = tuple(f"{d}/" for d in directories if d != directory and d.startswith(prefix))
    for path in repository.tracked:
        name = path.rpartition("/")[2]
        is_test = name.endswith("_test.py") or (name.startswith("test_") and name.endswith(".py"))
        if is_test and path.startswith(prefix) and not path.startswith(nested):
            return True
    return False


def _no_runner(projects: tuple[str, ...]) -> Skip:
    if len(projects) != 1:
        reason = "several projects and none at the root"
        return Skip("", f"python: {reason}, so no unit runner is chosen")
    reason = "the Poetry lock is not at the root"
    return Skip(projects[0], f"python: {reason}, so no unit runner is chosen")


def _unit_runner(repository: Repository, projects: tuple[str, ...]) -> tuple[str, ...] | None:
    if "" in projects:
        directory = ""
    elif len(projects) == 1:
        directory = projects[0]
    else:
        return None
    lock = repository.nearest(directory, tuple(_LOCKFILES))
    if lock is None:
        return ("python3", *_PYTEST_ARGS)
    lock_directory, name = lock
    if _LOCKFILES[name] == "poetry":
        return None if lock_directory else ("poetry", "run", "python", *_PYTEST_ARGS)
    project = ("--project", directory) if directory else ()
    return ("uv", "run", *project, "python", *_PYTEST_ARGS)
