"""Recover leftover delivery-owned preview environments."""

from __future__ import annotations

from pathlib import Path

from orchestra.conductor.dev.paths import state_root
from orchestra.conductor.dev.runtime import DevError, DevRuntime
from orchestra.conductor.dev.store import parse_identity, read_metadata
from orchestra.tools.cli_tool import identity_matches


def recover_job_environments() -> tuple[str, ...]:
    root = state_root()
    if not root.is_dir():
        return ()
    failures: list[str] = []
    for entry in sorted(root.iterdir()):
        if not entry.is_dir():
            continue
        try:
            metadata = read_metadata(entry)
        except ValueError as error:
            failures.append(f"{entry.name}: {error}")
            continue
        if metadata is None:
            continue
        owner = metadata.get("owner")
        if not isinstance(owner, str) or not owner.startswith("job:"):
            continue
        supervisor = parse_identity(metadata.get("supervisor"))
        if supervisor is not None and identity_matches(supervisor):
            continue
        worktree = metadata.get("worktree")
        if not isinstance(worktree, str) or not worktree:
            failures.append(f"{entry.name}: missing worktree")
            continue
        path = Path(worktree)
        if not path.is_dir():
            failures.append(f"{entry.name}: worktree is missing")
            continue
        try:
            DevRuntime(path, owner=owner, confine=metadata.get("confine") is True).release()
        except DevError as error:
            failures.append(f"{entry.name}: {error}")
    return tuple(failures)
