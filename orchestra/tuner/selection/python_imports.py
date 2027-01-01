"""Static imports of Python files."""

from __future__ import annotations

import ast
from pathlib import PurePosixPath

from orchestra.tools import Git


def imported_names(source: str | bytes, path: str = "") -> set[str]:
    found: set[str] = set()
    package = list(PurePosixPath(path).parent.parts) if path else []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                prefix = node.module.split(".") if node.module else []
            elif node.level - 1 > len(package):
                continue
            else:
                prefix = package[: len(package) - (node.level - 1)]
                prefix += node.module.split(".") if node.module else []
            if not prefix:
                continue
            dotted = ".".join(prefix)
            found.add(dotted)
            found.update(f"{dotted}.{alias.name}" for alias in node.names)
    return found


def importable_names(path: str) -> list[str]:
    """Names that can import `path`, also when a parent directory is on the import path."""
    parts = list(PurePosixPath(path).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return [
        ".".join(parts[start:]) for start in range(len(parts)) if not start or parts[start + 1 :]
    ]


def importers_by_name(git: Git, revision: str) -> dict[str, set[str]]:
    """Map each imported name, and each parent package of it, to the files that import it."""
    files: dict[str, str] = {}
    for record in git.ls_tree(revision).split("\0"):
        meta, _, path = record.partition("\t")
        if path.endswith(".py") and meta.split()[1] == "blob":
            files[path] = meta.split()[2]
    blobs = git.read_blobs(tuple(set(files.values())))
    found: dict[str, set[str]] = {}
    for path, object_id in files.items():
        try:
            names = imported_names(blobs[object_id], path)
        except SyntaxError as error:
            raise ValueError(f"cannot read the imports of {path}: {error}") from error
        for name in names:
            parts = name.split(".")
            for end in range(1, len(parts) + 1):
                found.setdefault(".".join(parts[:end]), set()).add(path)
    return found
