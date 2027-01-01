from __future__ import annotations

import hashlib
import json
import sys
import threading
from pathlib import Path

from orchestra.config.project_config import CheckSpec
from orchestra.tools import CliTool, Git
from orchestra.tools.errors import ToolError
from orchestra.tuner.catalog import normalize_scope, paths_in_scope


def execution_digest(check: CheckSpec, python: str | None = None) -> str:
    identity: dict[str, object] = {
        "command": check.command,
        "cwd": check.cwd,
        "plugin": check.plugin,
        "timeout": check.timeout,
    }
    if python:
        identity["python"] = python
    canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def scope_digest(root: Path, scope: tuple[str, ...], revision: str) -> str:
    return _tree_scope_digest(Git(root), scope, revision)


def index_scope_digest(root: Path, scope: tuple[str, ...]) -> str:
    git = Git(root)
    tree = git.write_tree()
    return _tree_scope_digest(git, scope, tree)


def _tree_scope_digest(git: Git, scope: tuple[str, ...], tree_ish: str) -> str:
    if not scope:
        tree = git.tree_of(tree_ish)
        return hashlib.sha256(f"tree {tree}\n".encode()).hexdigest()
    listing = git.ls_tree(tree_ish)
    patterns = normalize_scope(sorted(scope))
    entries = [entry for entry in listing.split("\0") if entry]
    paths = [entry.split("\t", 1)[1] for entry in entries]
    kept = set(paths_in_scope(patterns, paths))
    chosen = [entry for entry, path in zip(entries, paths, strict=True) if path in kept]
    return hashlib.sha256("".join(f"{entry}\0" for entry in chosen).encode("utf-8")).hexdigest()


POLICY_FILES = ("orchestra.toml", "pyproject.toml", "uv.lock")
_PYTHON_TOOL = "python"
_versions: dict[str, str | None] = {}
_versions_lock = threading.Lock()


def tool_version(root: Path, tool: str) -> str | None:
    with _versions_lock:
        if tool in _versions:
            return _versions[tool]
    probe = type("VersionProbe", (CliTool,), {"executable": tool})(root)
    try:
        found: str | None = str(probe.version)
    except ToolError:
        found = None
    with _versions_lock:
        _versions[tool] = found
    return found


def reset_tool_versions() -> None:
    with _versions_lock:
        _versions.clear()


def check_definition(check: CheckSpec) -> dict[str, object]:
    return {
        "command": check.command,
        "cwd": check.cwd,
        "plugin": check.plugin,
        "timeout": check.timeout,
        "scope": list(check.scope),
        "inputs": sorted(check.inputs),
        "tools": sorted(check.tools),
    }


def _policy_blobs(git: Git, revision: str) -> dict[str, str | None]:
    entries = [entry for entry in git.ls_tree(revision).split("\0") if entry]
    blobs = {entry.split("\t", 1)[1]: entry.split("\t", 1)[0] for entry in entries}
    return {name: blobs.get(name) for name in POLICY_FILES}


def definition_digest(root: Path, check: CheckSpec | None, revision: str) -> str:
    """Identify a check definition and the policy files at `revision`, without the tree."""
    identity: dict[str, object] = {
        "definition": None if check is None else check_definition(check),
        "policy": _policy_blobs(Git(root), revision),
    }
    canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def cache_key(
    root: Path,
    check: CheckSpec,
    revision: str,
    *,
    python: str | None = None,
    base: str | None = None,
) -> str | None:
    versions: dict[str, str] = {_PYTHON_TOOL: python or sys.version}
    for tool in sorted(set(check.tools)):
        found = tool_version(root, tool)
        if found is None:
            return None
        versions[tool] = found
    git = Git(root)
    identity: dict[str, object] = {
        "check": check.id,
        "definition": check_definition(check),
        "versions": versions,
        "policy": _policy_blobs(git, revision),
        "inputs": _tree_scope_digest(git, check.inputs, revision),
    }
    if check.plugin is not None:
        resolved = git.resolve(base) if base else None
        if resolved is not None and check.plugin == "test-impacted":
            resolved = git.merge_base(resolved, revision)
        identity["base"] = resolved
        identity["head_tree"] = git.tree_of(revision)
    canonical = json.dumps(identity, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
