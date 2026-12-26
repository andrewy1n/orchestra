"""The user's list of projects, kept in `~/.canon/projects.json`."""

from __future__ import annotations

import fcntl
import json
import os
import re
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.backend import open_backend
from orchestra.canon.errors import StoreError
from orchestra.canon.job import refuse_job_write
from orchestra.canon.project import Project, StoreBindingError
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.workspace import open_bound_project
from orchestra.tools.errors import OrchestraError, ToolError
from orchestra.tools.git import Git

PROJECT_ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
STORE_FAILURES = (StoreBindingError, StoreError, ToolError, OSError)


class RegistryError(OrchestraError):
    """The registry is unreadable, or refuses a change."""


@dataclass(frozen=True)
class RegisteredProject:
    id: str
    name: str
    root: Path

    def open(self, *, read_only: bool = False) -> Project:
        """Open the store this repo binds, ignoring CANON_STORE and ORCHESTRA_STORE."""
        if not self.root.is_dir():
            raise StoreBindingError(f"The repo of project {self.id} is missing: {self.root}")
        return open_bound_project(self.root, read_only=read_only)


def registry_path() -> Path:
    return Path.home() / ".canon" / "projects.json"


def registered_projects() -> list[RegisteredProject]:
    path = registry_path()
    if not path.exists():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise RegistryError(f"Cannot read the project registry {path}: {error}") from error
    try:
        data: JsonValue = json.loads(text)
    except json.JSONDecodeError as error:
        raise RegistryError(f"Invalid JSON in the project registry {path}: {error}") from error
    rows = data.get("projects") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise RegistryError(f"Invalid project registry {path}: expected a projects list")
    projects = [_parse(row, path) for row in rows]
    if len({project.id for project in projects}) != len(projects):
        raise RegistryError(f"Invalid project registry {path}: a project id is repeated")
    return projects


def find_project(project_id: str) -> RegisteredProject | None:
    return next((entry for entry in registered_projects() if entry.id == project_id), None)


def add_project(
    directory: Path, *, project_id: str | None = None, name: str | None = None
) -> RegisteredProject:
    """Register the primary checkout of `directory`. Repeating a registration changes nothing."""
    try:
        primary = Git(directory).find_primary_checkout() if directory.is_dir() else None
    except ToolError as error:
        raise RegistryError(f"Cannot inspect {directory}: {error}") from error
    root = (primary or directory).resolve()
    chosen = project_id or _slug(root.name)
    if not PROJECT_ID.fullmatch(chosen):
        raise RegistryError(
            f"Invalid project id {chosen!r}: use lowercase letters, digits and single hyphens. "
            "Set one with --id"
        )
    added = RegisteredProject(chosen, name or root.name, root)
    with _locked():
        projects = registered_projects()
        for entry in projects:
            if entry.root != root:
                continue
            if project_id in (None, entry.id) and name in (None, entry.name):
                return entry
            raise RegistryError(
                f"{root} is already registered as {entry.id} ({entry.name}). Remove it first"
            )
        try:
            opened = added.open(read_only=True)
        except STORE_FAILURES as error:
            raise RegistryError(f"Cannot open the store of {root}: {error}") from error
        for entry in projects:
            if entry.id == chosen:
                raise RegistryError(
                    f"Project id {chosen} already names {entry.root}. Set another with --id"
                )
            if not entry.root.is_dir():
                continue
            try:
                other = entry.open(read_only=True)
            except STORE_FAILURES as error:
                raise RegistryError(
                    f"Cannot compare {root} with project {entry.id}: {error}. "
                    "Repair or remove that project first"
                ) from error
            if same_records(opened, other):
                raise RegistryError(
                    f"{root} and project {entry.id} ({entry.root}) use the same record database. "
                    "Global stores are named after the repo directory. Rename one directory, "
                    "or bind one store as local"
                )
        _write([*projects, added])
    return added


def remove_project(project_id: str) -> RegisteredProject:
    """Forget a project. Its repo and its store are left alone."""
    with _locked():
        projects = registered_projects()
        removed = next((entry for entry in projects if entry.id == project_id), None)
        if removed is None:
            raise RegistryError(f"No project is registered as {project_id}")
        _write([entry for entry in projects if entry.id != project_id])
    return removed


def same_records(left: Project, right: Project) -> bool:
    """Return whether two projects read the same database, as worktrees of one repo do."""
    return open_backend(left.store_path, read_only=True).same_store(
        open_backend(right.store_path, read_only=True)
    )


def _parse(row: JsonValue, path: Path) -> RegisteredProject:
    if isinstance(row, dict):
        project_id, name, root = row.get("id"), row.get("name"), row.get("root")
        if (
            isinstance(project_id, str)
            and PROJECT_ID.fullmatch(project_id)
            and isinstance(name, str)
            and isinstance(root, str)
            and Path(root).is_absolute()
        ):
            return RegisteredProject(project_id, name, Path(root))
    raise RegistryError(
        f"Invalid project registry {path}: each project needs an id, a name and an absolute root"
    )


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


@contextmanager
def _locked() -> Generator[None, None, None]:
    path = registry_path()
    refuse_job_write(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.with_suffix(".lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield
    except OSError as error:
        raise RegistryError(f"Cannot update the project registry {path}: {error}") from error


def _write(projects: list[RegisteredProject]) -> None:
    rows: list[JsonValue] = []
    for entry in projects:
        row: JsonObject = {"id": entry.id, "name": entry.name, "root": str(entry.root)}
        rows.append(row)
    path = registry_path()
    descriptor, temporary = tempfile.mkstemp(prefix=".projects-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(json.dumps({"projects": rows}, indent=2) + "\n")
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
