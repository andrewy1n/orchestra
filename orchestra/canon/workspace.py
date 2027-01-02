from __future__ import annotations

import os
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from orchestra.canon.backend import open_backend
from orchestra.canon.errors import StoreError, StoreNotInitializedError, UnmigratedStoreError
from orchestra.canon.project import (
    NoArtifactStoreError,
    Project,
    StoreBindingError,
    bound_store_path,
    open_store,
)
from orchestra.canon.sqlite_backend import SqliteBackend
from orchestra.tools.command_kit import CommandError
from orchestra.tools.errors import OrchestraError

ORCHESTRA_STORE_ENV = "ORCHESTRA_STORE"


class Access(Enum):
    READ = "read"
    WRITE = "write"


class StoreNotReady(OrchestraError):
    def __init__(
        self, searched: tuple[Path, ...] = (), cause: StoreBindingError | None = None
    ) -> None:
        listed = ", ".join(str(path) for path in searched)
        detail = f"{cause}; " if cause is not None else ""
        super().__init__(f"no store found; {detail}searched: {listed}")
        self.searched = searched
        self.cause = cause


def not_ready_message(error: StoreNotReady, start: Path) -> str:
    searched = ", ".join(str(path) for path in error.searched)
    if error.cause is not None and not isinstance(error.cause, NoArtifactStoreError):
        return f"store_not_ready: {error.cause}; searched: {searched}"
    return f"store_not_ready: No artifact store for {start.resolve()}; searched: {searched}"


@dataclass(frozen=True)
class Workspace:
    root: Path
    store: Path | None = None
    access: Access = Access.WRITE
    pinned_without_records: bool = False
    opened: Project | None = field(default=None, compare=False, repr=False)

    @classmethod
    def resolve(
        cls,
        start: Path,
        store: Path | None = None,
        access: Access = Access.WRITE,
        *,
        allow_missing_replica: bool = False,
    ) -> Workspace:
        if store is not None:
            return cls._pinned(Path(store).expanduser(), access)
        env = os.environ.get(ORCHESTRA_STORE_ENV)
        if env:
            return cls._pinned(Path(env).expanduser(), access)
        current = start.resolve()
        searched: list[Path] = []
        for candidate in [current, *current.parents]:
            searched.append(candidate)
            try:
                found = open_store(
                    candidate, read_only=True, allow_missing_replica=allow_missing_replica
                )
            except UnmigratedStoreError:
                if access is not Access.WRITE:
                    raise
                found = open_store(candidate, read_only=False)
            # nosemgrep: orchestra.fail-loud-except -- a candidate with no store is not the workspace; try the next
            except (NoArtifactStoreError, StoreNotInitializedError):
                continue
            except StoreBindingError as exc:
                raise StoreNotReady(tuple(searched), exc) from exc
            reusable = found if access is Access.READ and found.read_only else None
            return cls(root=found.project_root, access=access, opened=reusable)
        raise StoreNotReady(tuple(searched))

    @classmethod
    def _pinned(cls, root: Path, access: Access) -> Workspace:
        try:
            pinned = bound_store_path(root, read_only=access is Access.READ)
            open_backend(pinned, read_only=True)
        except UnmigratedStoreError:
            if access is not Access.WRITE:
                raise
            pinned = bound_store_path(root)
        except (NoArtifactStoreError, StoreNotInitializedError) as exc:
            return cls(
                root=root,
                access=access,
                pinned_without_records=isinstance(exc, StoreNotInitializedError),
            )
        except StoreBindingError as exc:
            raise StoreNotReady((root,), exc) from exc
        return cls(root=root, store=pinned, access=access)

    def open(self) -> Project:
        if self.opened is not None:
            return self.opened
        try:
            return open_store(self.root, store=self.store, read_only=self.access is Access.READ)
        except StoreBindingError as exc:
            raise StoreNotReady((self.root,), exc) from exc
        except StoreNotInitializedError as exc:
            raise StoreNotReady((self.root,)) from exc


def resolve_for_command(
    start: Path, access: Access, *, store: Path | None = None, refused_exit: int = 2
) -> Workspace:
    try:
        workspace = Workspace.resolve(start, store, access)
        workspace.open().probe_records()
    except StoreNotReady as error:
        raise CommandError(not_ready_message(error, start), refused_exit) from error
    except StoreError as error:
        raise CommandError(f"store error: {error}", refused_exit) from error
    return workspace


def open_for_command(
    start: Path,
    access: Access,
    *,
    store: Path | None = None,
    refused_exit: int = 2,
    probe: bool = True,
) -> Project:
    try:
        project = Workspace.resolve(start, store, access).open()
        if probe:
            project.probe_records()
        return project
    except StoreNotReady as error:
        raise CommandError(not_ready_message(error, start), refused_exit) from error
    except StoreError as error:
        raise CommandError(f"store error: {error}", refused_exit) from error


def open_bound_project(root: Path, *, read_only: bool = False) -> Project:
    """Open the store that `root` binds, ignoring ORCHESTRA_STORE and CANON_STORE."""
    return open_store(root, store=bound_store_path(root, read_only=read_only), read_only=read_only)


def data_dir(project: Project) -> Path:
    """Return the directory that holds the store's data files, such as `canon.db`."""
    backend = open_backend(project.store_path, read_only=True)
    if not isinstance(backend, SqliteBackend):
        raise StoreError(f"the store at {project.store_path} has no data directory")
    return backend.data_root
