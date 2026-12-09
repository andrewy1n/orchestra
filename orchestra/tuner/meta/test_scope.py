"""Map changed line ranges of a test file to the test functions they touch."""

from __future__ import annotations

import ast
from collections.abc import Iterable
from dataclasses import dataclass

from orchestra.tuner.meta.diff import Hunk
from orchestra.tuner.meta.runner import parse_source


@dataclass(frozen=True)
class _Scope:
    name: str
    start: int
    end: int
    is_class: bool


def touched_ranges(hunks: Iterable[Hunk]) -> list[tuple[int, int]]:
    ranges: list[tuple[int, int]] = []
    for hunk in hunks:
        if hunk.new_count > 0:
            ranges.append((hunk.new_start, hunk.new_start + hunk.new_count - 1))
        else:
            ranges.append((hunk.new_start, hunk.new_start + 1))
    return ranges


def touched_tests(source: bytes, ranges: list[tuple[int, int]]) -> set[str] | None:
    """Return qualified names (``Class::name``) of tests that overlap ``ranges``.

    Returns ``None`` when ``source`` does not parse, so the caller judges every test.
    """
    tree = parse_source(source)
    if tree is None:
        return None
    scopes = _collect(tree, "")
    touched: set[str] = set()
    for low, high in ranges:
        inside = [scope for scope in scopes if scope.start <= high and scope.end >= low]
        functions = [scope for scope in inside if not scope.is_class]
        if functions:
            touched.update(scope.name for scope in functions)
            continue
        for klass in (scope for scope in inside if scope.is_class):
            prefix = klass.name + "::"
            touched.update(
                scope.name
                for scope in scopes
                if not scope.is_class and scope.name.startswith(prefix)
            )
    return touched


def qualified_name(node_id: str, path: str) -> str | None:
    prefix = path + "::"
    if not node_id.startswith(prefix):
        return None
    name = node_id[len(prefix) :]
    return name.split("[", 1)[0]


def _collect(parent: ast.AST, prefix: str) -> list[_Scope]:
    found: list[_Scope] = []
    for node in ast.iter_child_nodes(parent):
        if isinstance(node, ast.ClassDef):
            name = prefix + node.name
            found.append(_Scope(name, _start(node), _end(node), True))
            found.extend(_collect(node, name + "::"))
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            found.append(_Scope(prefix + node.name, _start(node), _end(node), False))
    return found


def _start(node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    return min([node.lineno, *(item.lineno for item in node.decorator_list)])


def _end(node: ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) -> int:
    return node.end_lineno if node.end_lineno is not None else node.lineno
