from __future__ import annotations

import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TypeGuard

from orchestra.tools.cargo import Cargo
from orchestra.tuner.profiles.contract import (
    Detection,
    ProfileError,
    ProposedCheck,
    Repository,
    Skip,
    join,
)


def _installed_clippy(directory: Path) -> bool:
    return Cargo(directory).has_clippy()


class RustDetector:
    markers: tuple[str, ...] = ("Cargo.toml",)

    def __init__(self, has_clippy: Callable[[Path], bool] | None = None) -> None:
        self._has_clippy: Callable[[Path], bool] = has_clippy or _installed_clippy

    def detect(self, repository: Repository, directories: tuple[str, ...]) -> Detection:
        workspaces = {
            directory: workspace
            for directory in directories
            if (workspace := _workspace(repository, directory)) is not None
        }
        checks: list[ProposedCheck] = []
        skipped: list[Skip] = []
        for directory in directories:
            if _is_member(directory, workspaces):
                continue
            checks.append(
                ProposedCheck(
                    "rust", "fmt", directory, "static", "cargo fmt --all --check", "commit"
                )
            )
            if self._has_clippy(repository.root / directory):
                command = "cargo clippy --workspace --all-targets -- -D warnings"
                checks.append(
                    ProposedCheck("rust", "clippy", directory, "static", command, "commit")
                )
            else:
                skipped.append(Skip(directory, "rust: clippy is not installed"))
            checks.append(
                ProposedCheck(
                    "rust",
                    "test",
                    directory,
                    "dynamic",
                    "cargo test --workspace",
                    "phase-verify",
                )
            )
        return Detection(checks=tuple(checks), skipped=tuple(skipped))


def _is_table(value: object) -> TypeGuard[Mapping[str, object]]:
    return isinstance(value, dict)


def _workspace(repository: Repository, directory: str) -> Mapping[str, object] | None:
    if sys.version_info >= (3, 11):
        import tomllib
    else:
        import tomli as tomllib
    try:
        data: object = tomllib.loads(repository.read(directory, "Cargo.toml"))
    except ValueError as error:
        path = join(directory, "Cargo.toml")
        raise ProfileError(f"invalid TOML in {path}: {error}") from error
    workspace = data.get("workspace") if _is_table(data) else None
    return workspace if _is_table(workspace) else None


def _is_member(directory: str, workspaces: Mapping[str, Mapping[str, object]]) -> bool:
    if directory in workspaces:
        return False
    for root, workspace in workspaces.items():
        prefix = f"{root}/" if root else ""
        if not directory.startswith(prefix):
            continue
        excluded = workspace.get("exclude")
        entries = excluded if _is_list(excluded) else []
        names = [str(item).removeprefix("./").rstrip("/") for item in entries]
        relative = directory.removeprefix(prefix)
        if not any(relative == name or relative.startswith(f"{name}/") for name in names):
            return True
    return False


def _is_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)
