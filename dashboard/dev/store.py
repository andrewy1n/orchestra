from __future__ import annotations

import os
from pathlib import Path

from dashboard.dev.errors import DashboardDevError
from orchestra.canon.project import Project
from orchestra.canon.workspace import ORCHESTRA_STORE_ENV, Access, StoreNotReady, Workspace

_DROP_ENV_PREFIXES = ("CANON_",)
_DROP_ENV_KEYS = frozenset(
    {
        "ORCHESTRA_JOB",
        ORCHESTRA_STORE_ENV,
        "ORCHESTRA_PINNED_CODE",
        "ORCHESTRA_PROCESS_TREE",
        "ORCHESTRA_PROCESS_OWNER",
    }
)


def isolate_store_environment() -> None:
    for key in list(os.environ):
        if key in _DROP_ENV_KEYS or key.startswith(_DROP_ENV_PREFIXES):
            os.environ.pop(key, None)


def project_root(data_root: Path) -> Path:
    return data_root / "project"


def store_path(project: Path) -> Path:
    return project / ".canon"


def fake_bin(data_root: Path) -> Path:
    return data_root / "bin"


def seed_marker(data_root: Path) -> Path:
    return data_root / "seed"


def open_preview_store(data_root: Path) -> Project:
    isolate_store_environment()
    root = project_root(data_root)
    store = store_path(root)
    if not root.is_dir() or not store.is_dir():
        raise DashboardDevError(f"preview store is missing: {store}")
    try:
        return Workspace.resolve(root, store=store, access=Access.WRITE).open()
    except (StoreNotReady, OSError, ValueError) as error:
        raise DashboardDevError(f"preview store failed: {error}") from error
