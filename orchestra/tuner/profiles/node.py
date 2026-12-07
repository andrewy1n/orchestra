from __future__ import annotations

import json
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

_LOCKFILES = {
    "package-lock.json": "npm",
    "npm-shrinkwrap.json": "npm",
    "pnpm-lock.yaml": "pnpm",
    "yarn.lock": "yarn",
    "bun.lock": "bun",
    "bun.lockb": "bun",
}
_SCRIPTS: tuple[tuple[str, FirstLevel, CheckKind], ...] = (
    ("lint", "commit", "static"),
    ("typecheck", "task-close", "static"),
    ("check", "task-close", "static"),
    ("test", "phase-verify", "dynamic"),
    ("build", "land", "static"),
)
_NPM_PLACEHOLDER_TEST = "no test specified"


class NodeDetector:
    markers: tuple[str, ...] = ("package.json",)

    def detect(self, repository: Repository, directories: tuple[str, ...]) -> Detection:
        checks: list[ProposedCheck] = []
        setups: dict[str, Setup] = {}
        skipped: list[Skip] = []
        for directory in directories:
            scripts = _scripts(repository, directory)
            wanted = [entry for entry in _SCRIPTS if _is_real(entry[0], scripts.get(entry[0]))]
            if not wanted:
                continue
            lock = repository.nearest(directory, tuple(_LOCKFILES))
            if lock is None:
                skipped.append(Skip(directory, "node: no lockfile, so no install can be proposed"))
                continue
            lock_directory, name = lock
            manager = _LOCKFILES[name]
            install = _install(repository, lock_directory, manager)
            setups[lock_directory] = Setup(
                "node", lock_directory, f"test -d node_modules || {install}", install
            )
            checks.extend(
                ProposedCheck(
                    "node",
                    script,
                    directory,
                    kind,
                    f"{manager} run {script}",
                    level,
                    lock_directory,
                )
                for script, level, kind in wanted
            )
        return Detection(tuple(checks), tuple(setups.values()), tuple(skipped))


def _is_table(value: object) -> TypeGuard[Mapping[str, object]]:
    return isinstance(value, dict)


def _manifest(repository: Repository, directory: str) -> Mapping[str, object]:
    try:
        data: object = json.loads(repository.read(directory, "package.json"))
    except json.JSONDecodeError as error:
        path = join(directory, "package.json")
        raise ProfileError(f"invalid JSON in {path}: {error}") from error
    return data if _is_table(data) else {}


def _scripts(repository: Repository, directory: str) -> Mapping[str, object]:
    scripts = _manifest(repository, directory).get("scripts")
    return scripts if _is_table(scripts) else {}


def _is_real(name: str, command: object) -> bool:
    if not isinstance(command, str) or not command.strip():
        return False
    return not (name == "test" and _NPM_PLACEHOLDER_TEST in command)


def _install(repository: Repository, directory: str, manager: str) -> str:
    if manager == "npm":
        return "npm ci"
    if manager == "yarn" and _is_yarn_berry(repository, directory):
        return "yarn install --immutable"
    return f"{manager} install --frozen-lockfile"


def _is_yarn_berry(repository: Repository, directory: str) -> bool:
    if repository.has(directory, ".yarnrc.yml"):
        return True
    if not repository.has(directory, "package.json"):
        return False
    pinned = _manifest(repository, directory).get("packageManager")
    return (
        isinstance(pinned, str) and pinned.startswith("yarn@") and not pinned.startswith("yarn@1.")
    )
