from __future__ import annotations

import hashlib
import json
from pathlib import Path

from orchestra.canon.project_config import CheckSpec
from orchestra.tools import Git
from orchestra.tools.errors import ToolError
from orchestra.tuner.catalog import paths_in_scope


def execution_digest(check: CheckSpec) -> str:
    identity = {
        "command": check.command,
        "cwd": check.cwd,
        "plugin": check.plugin,
        "timeout": check.timeout,
    }
    canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def scope_digest(root: Path, scope: tuple[str, ...], revision: str) -> str:
    return _tree_scope_digest(Git(root), scope, revision)


def index_scope_digest(root: Path, scope: tuple[str, ...]) -> str:
    git = Git(root)
    tree = _git_out(git, "write-tree").strip()
    return _tree_scope_digest(git, scope, tree)


def _tree_scope_digest(git: Git, scope: tuple[str, ...], tree_ish: str) -> str:
    if not scope:
        tree = _git_out(git, "rev-parse", "--verify", f"{tree_ish}^{{tree}}").strip()
        return hashlib.sha256(f"tree {tree}\n".encode()).hexdigest()
    listing = _git_out(git, "ls-tree", "-r", "-z", tree_ish)
    patterns = [p for item in sorted(scope) for p in _patterns(item)]
    entries = [entry for entry in listing.split("\0") if entry]
    paths = [entry.split("\t", 1)[1] for entry in entries]
    kept = set(paths_in_scope(patterns, paths))
    chosen = [entry for entry, path in zip(entries, paths, strict=True) if path in kept]
    return hashlib.sha256("".join(f"{entry}\0" for entry in chosen).encode("utf-8")).hexdigest()


def _patterns(item: str) -> list[str]:
    if any(char in item for char in "*?"):
        return [item]
    plain = item.rstrip("/")
    return [plain, f"{plain}/**"]


def _git_out(git: Git, *args: str) -> str:
    result = git.run(*args)
    if result.returncode != 0:
        raise ToolError(
            f"git {args[0]} failed: {result.stderr.strip()}",
            ["git", *args],
            result.returncode,
            result.stderr,
        )
    return result.stdout
