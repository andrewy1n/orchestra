"""Map changed line ranges of a test file to the test functions they touch."""

from __future__ import annotations

import ast
from collections.abc import Iterable
from dataclasses import dataclass

from orchestra.tuner.meta.diff import Hunk
from orchestra.tuner.meta.runner import parse_source


@dataclass(frozen=True)
class ChangedScope:
    names: frozenset[str]
    whole_file: bool

    def covers(self, name: str) -> bool:
        return self.whole_file or name in self.names


WHOLE_FILE = ChangedScope(frozenset(), True)


@dataclass(frozen=True)
class _Function:
    name: str
    start: int
    end: int


def touched_ranges(hunks: Iterable[Hunk]) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    for hunk in hunks:
        if hunk.new_count > 0:
            ranges.append((hunk.new_start, hunk.new_start + hunk.new_count - 1))
        else:
            ranges.append((hunk.new_start, hunk.new_start + 1))
    return ranges


def touched_tests(source: bytes, ranges: list[tuple[int, int]]) -> ChangedScope:
    """Return the tests that overlap ``ranges``, or the whole file.

    A changed line outside every test function (a helper, fixture, parametrize data
    or class body) widens the scope to the whole file, as does source that does not
    parse. Blank lines, comments and top-level imports do not widen it.
    """
    tree = parse_source(source)
    if tree is None:
        return WHOLE_FILE
    lines = source.decode("utf-8", errors="replace").splitlines()
    tests = [
        scope for scope in _collect(tree, "") if scope.name.rsplit("::", 1)[-1].startswith("test")
    ]
    imports = _import_lines(tree)
    names: set[str] = set()
    for low, high in ranges:
        for number in range(low, min(high, len(lines)) + 1):
            text = lines[number - 1].strip()
            if not text or text.startswith("#") or number in imports:
                continue
            hit = [scope for scope in tests if scope.start <= number <= scope.end]
            if not hit:
                return WHOLE_FILE
            names.update(scope.name for scope in hit)
    return ChangedScope(frozenset(names), False)


def qualified_name(node_id: str, path: str) -> str | None:
    prefix = path + "::"
    if not node_id.startswith(prefix):
        return None
    return node_id[len(prefix) :].split("[", 1)[0]


def _import_lines(tree: ast.Module) -> set[int]:
    found: set[int] = set()
    for node in tree.body:
        if isinstance(node, ast.Import | ast.ImportFrom):
            found.update(range(node.lineno, (node.end_lineno or node.lineno) + 1))
    return found


def _collect(parent: ast.AST, prefix: str) -> list[_Function]:
    found: list[_Function] = []
    for node in ast.iter_child_nodes(parent):
        if isinstance(node, ast.ClassDef):
            found.extend(_collect(node, prefix + node.name + "::"))
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            start = min([node.lineno, *(item.lineno for item in node.decorator_list)])
            found.append(_Function(prefix + node.name, start, node.end_lineno or node.lineno))
    return found
