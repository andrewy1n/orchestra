"""Small AST-guided source mutations for the lines a branch changed."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from dataclasses import dataclass

_SNIPPET_LIMIT = 60

_COMPARE: dict[type[ast.cmpop], tuple[str, str, re.Pattern[bytes]]] = {
    ast.Lt: ("<", "<=", re.compile(rb"(?<![<>=!])<(?![=<>])")),
    ast.LtE: ("<=", "<", re.compile(rb"<=")),
    ast.Gt: (">", ">=", re.compile(rb"(?<![<>=!\-])>(?![=>])")),
    ast.GtE: (">=", ">", re.compile(rb">=")),
    ast.Eq: ("==", "!=", re.compile(rb"==")),
    ast.NotEq: ("!=", "==", re.compile(rb"!=")),
}
_GUARD_EXITS = (ast.Return, ast.Raise, ast.Continue, ast.Break)


@dataclass(frozen=True)
class Edit:
    start: int
    end: int
    text: bytes


@dataclass(frozen=True)
class Mutation:
    path: str
    line: int
    old: str
    new: str
    edits: tuple[Edit, ...]

    def describe(self) -> str:
        return f"{self.path}:{self.line} {self.old} -> {self.new}"


def apply_mutation(source: bytes, mutation: Mutation) -> bytes:
    mutated = source
    for edit in sorted(mutation.edits, key=lambda item: item.start, reverse=True):
        mutated = mutated[: edit.start] + edit.text + mutated[edit.end :]
    return mutated


def generate_mutations(path: str, source: bytes, lines: frozenset[int]) -> list[Mutation]:
    """Return every operator mutation of nodes that start on ``lines``, in source order."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    finder = _Finder(path, source, lines, tree)
    found = sorted(finder.find(), key=lambda item: (item.line, item.edits[0].start, item.new))
    valid: list[Mutation] = []
    for mutation in found:
        mutated = apply_mutation(source, mutation)
        if mutated == source:
            continue
        try:
            ast.parse(mutated)
        except SyntaxError:
            continue
        valid.append(mutation)
    return valid


class _Finder:
    def __init__(self, path: str, source: bytes, lines: frozenset[int], tree: ast.Module) -> None:
        self._path = path
        self._source = source
        self._lines = lines
        self._tree = tree
        self._offsets = _line_offsets(source)
        self._parents: dict[ast.AST, ast.AST] = {
            child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)
        }

    def find(self) -> Iterator[Mutation]:
        guard_exits: set[ast.stmt] = set()
        for node in ast.walk(self._tree):
            if not isinstance(node, (ast.expr, ast.stmt)) or node.lineno not in self._lines:
                continue
            if isinstance(node, ast.Compare):
                yield from self._compare(node)
            elif isinstance(node, ast.BoolOp):
                yield from self._bool_op(node)
            elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
                yield from self._constant(node, node.value)
            elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
                yield from self._drop_not(node)
            elif isinstance(node, ast.If) and self._is_guard(node):
                guard_exits.add(node.body[-1])
                yield from self._replace_statement(node)
        for node in ast.walk(self._tree):
            if (
                isinstance(node, ast.Return)
                and node.lineno in self._lines
                and node not in guard_exits
                and not isinstance(self._parents.get(node), (ast.FunctionDef, ast.AsyncFunctionDef))
            ):
                yield from self._replace_statement(node)

    def _compare(self, node: ast.Compare) -> Iterator[Mutation]:
        operands = [node.left, *node.comparators]
        for index, operator in enumerate(node.ops):
            entry = _COMPARE.get(type(operator))
            gap = self._gap(operands[index], operands[index + 1])
            if entry is None or gap is None:
                continue
            old, new, pattern = entry
            match = pattern.search(self._source[gap[0] : gap[1]])
            if match is not None:
                edit = Edit(gap[0] + match.start(), gap[0] + match.end(), new.encode())
                yield Mutation(self._path, node.lineno, old, new, (edit,))

    def _bool_op(self, node: ast.BoolOp) -> Iterator[Mutation]:
        old, new = ("and", "or") if isinstance(node.op, ast.And) else ("or", "and")
        pattern = re.compile(rb"\b" + old.encode() + rb"\b")
        edits: list[Edit] = []
        for left, right in zip(node.values, node.values[1:], strict=False):
            gap = self._gap(left, right)
            match = None if gap is None else pattern.search(self._source[gap[0] : gap[1]])
            if gap is None or match is None:
                return
            edits.append(Edit(gap[0] + match.start(), gap[0] + match.end(), new.encode()))
        yield Mutation(self._path, node.lineno, old, new, tuple(edits))

    def _constant(self, node: ast.Constant, value: bool) -> Iterator[Mutation]:
        span = self._span(node)
        if span is not None:
            new = str(not value)
            yield Mutation(
                self._path, node.lineno, str(value), new, (Edit(span[0], span[1], new.encode()),)
            )

    def _drop_not(self, node: ast.UnaryOp) -> Iterator[Mutation]:
        span = self._span(node)
        if span is None or self._source[span[0] : span[0] + 3] != b"not":
            return
        spaces = re.match(rb"\s*", self._source[span[0] + 3 : span[1]])
        end = span[0] + 3 + (0 if spaces is None else spaces.end())
        old = self._snippet(span)
        yield Mutation(
            self._path,
            node.lineno,
            old,
            old[3:].lstrip(),
            (Edit(span[0], end, b""),),
        )

    def _is_guard(self, node: ast.If) -> bool:
        parent = self._parents.get(node)
        is_elif = isinstance(parent, ast.If) and node in parent.orelse
        return not node.orelse and not is_elif and isinstance(node.body[-1], _GUARD_EXITS)

    def _replace_statement(self, node: ast.stmt) -> Iterator[Mutation]:
        span = self._span(node)
        if span is not None:
            yield Mutation(
                self._path,
                node.lineno,
                self._snippet(span),
                "pass",
                (Edit(span[0], span[1], b"pass"),),
            )

    def _snippet(self, span: tuple[int, int]) -> str:
        text = self._source[span[0] : span[1]].decode("utf-8", errors="replace")
        first = text.splitlines()[0] if text else ""
        return first if len(first) <= _SNIPPET_LIMIT else first[:_SNIPPET_LIMIT] + "..."

    def _gap(self, left: ast.expr, right: ast.expr) -> tuple[int, int] | None:
        left_span = self._span(left)
        right_span = self._span(right)
        if left_span is None or right_span is None:
            return None
        return left_span[1], right_span[0]

    def _span(self, node: ast.expr | ast.stmt) -> tuple[int, int] | None:
        if node.end_lineno is None or node.end_col_offset is None:
            return None
        return (
            self._offsets[node.lineno - 1] + node.col_offset,
            self._offsets[node.end_lineno - 1] + node.end_col_offset,
        )


def _line_offsets(source: bytes) -> list[int]:
    offsets = [0]
    for line in source.splitlines(keepends=True):
        offsets.append(offsets[-1] + len(line))
    return offsets
