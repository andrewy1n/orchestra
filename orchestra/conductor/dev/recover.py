"""Recover leftover delivery-owned preview environments."""

from __future__ import annotations

from pathlib import Path

from orchestra.canon.types import JsonObject
from orchestra.conductor.dev.paths import AssignedWorktree, environment_dir, state_root
from orchestra.conductor.dev.runtime import DevRuntime
from orchestra.conductor.dev.store import parse_identity, read_metadata
from orchestra.tools.cli_tool import identity_matches, process_alive, process_start_time
from orchestra.tools.errors import OrchestraError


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
        owner_alive = _owner_alive(metadata)
        if owner_alive is True:
            continue
        if owner_alive is None:
            supervisor = parse_identity(metadata.get("supervisor"))
            if supervisor is not None and identity_matches(supervisor):
                continue
        worktree = metadata.get("worktree")
        if not isinstance(worktree, str) or not worktree:
            failures.append(f"{entry.name}: missing worktree")
            continue
        path = Path(worktree)
        if not path.is_absolute() or environment_dir(path).name != entry.name:
            failures.append(f"{entry.name}: recorded worktree does not match this environment")
            continue
        try:
            DevRuntime(
                path,
                owner=owner,
                confine=metadata.get("confine") is True,
                assigned=AssignedWorktree(path, 0, 0),
            ).release()
        except (OrchestraError, OSError, ValueError) as error:
            failures.append(f"{entry.name}: {error}")
    return tuple(failures)


def _owner_alive(metadata: JsonObject) -> bool | None:
    recorded = metadata.get("owner_identity")
    if not isinstance(recorded, dict):
        return None
    pid = recorded.get("pid")
    start_time = recorded.get("start_time")
    if type(pid) is not int or type(start_time) is not int:
        return None
    return process_alive(pid) and process_start_time(pid) == start_time
