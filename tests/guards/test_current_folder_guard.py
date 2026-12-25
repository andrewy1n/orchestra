from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.guard_scan import scan_python, unmatched_entries

ROOT = Path(__file__).resolve().parents[2]
ENTRY_POINTS = (
    "orchestra/*/cli.py",
    "orchestra/conductor/cli/**/*.py",
    "orchestra/canon/store_commands.py",
    "orchestra/views/status.py",
    "orchestra/stage/install.py",
    "orchestra/stage/hooks.py",
    "orchestra/stage/hook_client.py",
    "orchestra/stage/hook_server.py",
    "dashboard/backend/server/__main__.py",
)
BASE_OWNER = Path("orchestra/score/planning/phase.py")
FOLDER_READS = {"pathlib.Path.cwd", "os.getcwd", "os.getcwdb"}


def _imports(tree: ast.Module) -> dict[str, str]:
    aliases: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for name in node.names:
                local = name.asname or name.name.split(".")[0]
                aliases[local] = name.name if name.asname else local
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            for name in node.names:
                aliases[name.asname or name.name] = f"{node.module}.{name.name}"
    return aliases


def _qualified_name(node: ast.expr, aliases: dict[str, str]) -> str:
    if isinstance(node, ast.Name):
        return aliases.get(node.id, node.id)
    if isinstance(node, ast.Attribute):
        return f"{_qualified_name(node.value, aliases)}.{node.attr}"
    return ""


def _literal(node: ast.expr, value: str) -> bool:
    return isinstance(node, ast.Constant) and node.value == value


def _folder_reads(tree: ast.Module) -> Iterator[int]:
    aliases = _imports(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            target = _qualified_name(node.func, aliases)
            if target in FOLDER_READS or (
                target == "pathlib.Path"
                and not node.keywords
                and (not node.args or all(_literal(arg, ".") for arg in node.args))
            ):
                yield node.lineno


def _base_name(name: str) -> bool:
    return "base" in name.lstrip("-").replace("-", "_").split("_")


def _base_defaults(tree: ast.Module) -> Iterator[int]:
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            positional = node.args.posonlyargs + node.args.args
            defaults = node.args.defaults
            pairs = zip(positional[len(positional) - len(defaults) :], defaults, strict=True)
            keyword_pairs = zip(node.args.kwonlyargs, node.args.kw_defaults, strict=True)
            for parameter, value in (*pairs, *keyword_pairs):
                if value is not None and _base_name(parameter.arg) and _literal(value, "main"):
                    yield value.lineno
        elif isinstance(node, ast.Call):
            option = isinstance(node.func, ast.Attribute) and node.func.attr in {
                "add_argument",
                "option",
            }
            if option and any(
                isinstance(arg, ast.Constant)
                and isinstance(arg.value, str)
                and arg.value.startswith("--")
                and _base_name(arg.value)
                for arg in node.args
            ):
                for keyword in node.keywords:
                    if keyword.arg == "default" and _literal(keyword.value, "main"):
                        yield keyword.value.lineno


def test_production_folder_and_base_ownership() -> None:
    entry_files = {
        entry: {path.relative_to(ROOT) for path in ROOT.glob(entry)} for entry in ENTRY_POINTS
    }
    matched: set[str] = set()
    violations: set[str] = set()
    for path, tree in scan_python(ROOT, ("orchestra", "dashboard/backend")):
        entries = {entry for entry, files in entry_files.items() if path in files}
        matched.update(entries)
        if not entries:
            violations.update(
                f"{path}:{line}: reads the current folder" for line in _folder_reads(tree)
            )
        if path.parts[0] == "orchestra" and path.parts[1] != "tuner" and path != BASE_OWNER:
            violations.update(
                f"{path}:{line}: declares a main base default" for line in _base_defaults(tree)
            )
    violations.update(
        f"{entry}: entry point matches no file"
        for entry in unmatched_entries(ENTRY_POINTS, matched)
    )
    assert not violations, "\n".join(sorted(violations))


@pytest.mark.parametrize(
    ("import_line", "expression"),
    [
        ("from pathlib import Path", "Path.cwd()"),
        ("from pathlib import Path as P", "P('.')"),
        ("import pathlib as paths", "paths.Path()"),
        ("import pathlib as paths", "paths.Path.cwd()"),
        ("import os", "os.getcwd()"),
        ("import os as system", "system.getcwdb()"),
        ("from os import getcwd as here", "here()"),
        ("from os import getcwdb as here", "here()"),
    ],
)
def test_seeded_folder_read(import_line: str, expression: str) -> None:
    tree = ast.parse(f"{import_line}\n{expression}\n")
    assert list(_folder_reads(tree)) == [2]


def test_seeded_base_defaults() -> None:
    tree = ast.parse(
        'def a(root, base="main", /): ...\n'
        'def b(*, base_branch="main"): ...\n'
        'parser.add_argument("--base", default="main")\n'
        'parser.add_argument("--diff-base", default="main")\n'
        'def c(branch="main", *, base=None): ...\n'
    )
    assert list(_base_defaults(tree)) == [1, 2, 3, 4]


def test_explicit_paths_are_allowed() -> None:
    tree = ast.parse('from pathlib import Path as P, PurePath\nP(root)\nPurePath(".")\n')
    assert list(_folder_reads(tree)) == []
