from __future__ import annotations

import ast
import json
from collections import defaultdict
from pathlib import Path

from tests.guard_scan import GuardScanError, load_entries, scan_python, unmatched_entries

COMPONENTS = ("score", "composer", "conductor", "tuner")


def owner_map(package: Path) -> dict[str, set[str]]:
    owners: dict[str, set[str]] = defaultdict(set)
    for component in COMPONENTS:
        schema = json.loads((package / component / "schemas" / f"{component}.json").read_text())
        for record_type in schema["types"].values():
            for field in record_type.get("fields", {}):
                owners[field].add(component)
    return owners


def _receiver_name(node: ast.expr) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return ""


def _literal_keys(tree: ast.AST):
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Subscript)
            and _receiver_name(node.value) == "payload"
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, str)
        ):
            yield node.slice.value
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "get"
            and _receiver_name(node.func.value) == "payload"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            yield node.args[0].value


def foreign_reads(
    source: str, component: str, module: str, owners: dict[str, set[str]]
) -> set[str]:
    return _tree_reads(ast.parse(source), component, module, owners)


def _tree_reads(
    tree: ast.AST, component: str, module: str, owners: dict[str, set[str]]
) -> set[str]:
    found: set[str] = set()
    for key in _literal_keys(tree):
        key_owners = owners.get(key)
        if key_owners and len(key_owners) == 1 and component not in key_owners:
            found.add(f"{module} {key}")
    return found


def scan_package(package: Path, owners: dict[str, set[str]]) -> set[str]:
    folders = [f"{package.name}/{c}" for c in COMPONENTS if (package / c).is_dir()]
    found: set[str] = set()
    for rel, tree in scan_python(package.parent, folders):
        parts = rel.with_suffix("").parts
        if parts[-1] == "__init__":
            parts = parts[:-1]
        found |= _tree_reads(tree, rel.parts[1], ".".join(parts), owners)
    return found


class MissingAllowlistError(GuardScanError, FileNotFoundError):
    pass


def load_allowlist(path: Path) -> list[str]:
    if not path.is_file():
        raise MissingAllowlistError(f"{path}: allowlist is missing")
    return load_entries(path)


def allowlist_problems(package: Path, owners: dict[str, set[str]], allowlist: Path) -> list[str]:
    entries = load_allowlist(allowlist)
    found = scan_package(package, owners)
    problems = [
        f"foreign payload read not in the allowlist: {site}"
        for site in sorted(found - set(entries))
    ]
    problems.extend(
        f"stale allowlist entry, remove it: {entry}" for entry in unmatched_entries(entries, found)
    )
    return problems
