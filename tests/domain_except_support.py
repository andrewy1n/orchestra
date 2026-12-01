import ast
import re
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from tests.guard_scan import DEFAULT_ROOTS, load_entries, scan_python

MODULE_SCOPE = "<module>"
BARE = "<bare>"
BOUNDARY_FILE = Path(__file__).parent / "guards" / "boundary_modules.txt"
SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


@dataclass(frozen=True)
class HandlerIdentity:
    path: str
    name: str
    types: tuple[str, ...]
    index: int

    def __str__(self) -> str:
        return f"{self.path}::{self.name}::{','.join(self.types)}::{self.index}"


def caught_names(node: ast.expr | None) -> list[str]:
    if node is None:
        return [BARE]
    if isinstance(node, ast.Tuple):
        return [name for element in node.elts for name in caught_names(element)]
    if isinstance(node, ast.Attribute):
        return [node.attr]
    if isinstance(node, ast.Name):
        return [node.id]
    return [ast.unparse(node)]


def walk_handlers(node: ast.AST, scope: tuple[str, ...]) -> Iterator[tuple[str, ast.ExceptHandler]]:
    for child in ast.iter_child_nodes(node):
        if isinstance(child, SCOPES):
            yield from walk_handlers(child, (*scope, child.name))
            continue
        if isinstance(child, ast.ExceptHandler):
            yield ".".join(scope) or MODULE_SCOPE, child
        yield from walk_handlers(child, scope)


def handlers_in(
    path: Path, tree: ast.Module
) -> Iterator[tuple[HandlerIdentity, int, ast.ExceptHandler]]:
    seen: Counter[tuple[str, tuple[str, ...]]] = Counter()
    for name, handler in sorted(walk_handlers(tree, ()), key=lambda item: item[1].lineno):
        types = tuple(sorted(caught_names(handler.type)))
        index = seen[(name, types)]
        seen[(name, types)] += 1
        yield HandlerIdentity(path.as_posix(), name, types, index), handler.lineno, handler


def ends_in_raise(handler: ast.ExceptHandler) -> bool:
    return isinstance(handler.body[-1], ast.Raise)


def glob_regex(glob: str) -> re.Pattern[str]:
    parts: list[str] = []
    index = 0
    while index < len(glob):
        if glob.startswith("**/", index):
            parts.append("(?:.*/)?")
            index += 3
        elif glob.startswith("**", index):
            parts.append(".*")
            index += 2
        elif glob[index] == "*":
            parts.append("[^/]*")
            index += 1
        elif glob[index] == "?":
            parts.append("[^/]")
            index += 1
        else:
            parts.append(re.escape(glob[index]))
            index += 1
    return re.compile("".join(parts))


def load_boundaries(path: Path) -> list[str]:
    return load_entries(path)


def matching_modules(root: Path, globs: Sequence[str]) -> dict[str, list[str]]:
    patterns = {glob: glob_regex(glob) for glob in globs}
    modules = [path.as_posix() for path, _ in scan_python(root, DEFAULT_ROOTS)]
    return {
        glob: [module for module in modules if pattern.fullmatch(module)]
        for glob, pattern in patterns.items()
    }


def handler_findings(
    root: Path, scan_roots: Sequence[str], *, boundaries: Sequence[str] = ()
) -> list[str]:
    patterns = [glob_regex(glob) for glob in boundaries]
    return sorted(
        f"{identity.path}:{line}: {identity}: raise, or add an entry with a reason"
        for path, tree in scan_python(root, scan_roots)
        if not any(pattern.fullmatch(path.as_posix()) for pattern in patterns)
        for identity, line, handler in handlers_in(path, tree)
        if not ends_in_raise(handler)
    )
