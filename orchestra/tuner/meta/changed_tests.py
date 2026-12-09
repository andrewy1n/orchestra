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


@dataclass(frozen=True)
class Span:
    low: int
    high: int
    deleted: bool
    removed_code: bool


def touched_ranges(hunks: Iterable[Hunk]) -> list[Span]:
    spans: list[Span] = []
    for hunk in hunks:
        removed_code = any(_is_code(line) for line in hunk.removed)
        if hunk.new_count > 0:
            spans.append(
                Span(hunk.new_start, hunk.new_start + hunk.new_count - 1, False, removed_code)
            )
        else:
            spans.append(Span(hunk.new_start, hunk.new_start, True, removed_code))
    return spans


def touched_tests(source: bytes, spans: list[Span]) -> ChangedScope:
    """Return the tests that overlap ``spans``, or the whole file.

    A changed line outside every test function (a helper, fixture, parametrize data
    or class body) widens the scope to the whole file, as does source that does not
    parse. A deletion widens it unless both lines around the gap sit inside one test. Blank
    lines, comments and top-level imports do not widen it.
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
    for span in spans:
        added_code = False
        if not span.deleted:
            for number in range(span.low, min(span.high, len(lines)) + 1):
                text = lines[number - 1].strip()
                if not text or text.startswith("#") or number in imports:
                    continue
                added_code = True
                hit = _covering(tests, number)
                if not hit:
                    return WHOLE_FILE
                names.update(scope.name for scope in hit)
        if span.removed_code and not added_code:
            before, after = (
                (span.low, span.low + 1) if span.deleted else (span.low - 1, span.high + 1)
            )
            below = {scope.name for scope in _covering(tests, after)}
            hit = [scope for scope in _covering(tests, before) if scope.name in below]
            if not hit:
                return WHOLE_FILE
            names.update(scope.name for scope in hit)
    return ChangedScope(frozenset(names), False)


def _covering(tests: list[_Function], number: int) -> list[_Function]:
    return [scope for scope in tests if scope.start <= number <= scope.end]


def _is_code(line: str) -> bool:
    text = line.strip()
    return bool(text) and not text.startswith(("#", "import ", "from "))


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
