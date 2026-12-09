"""Classify a diff hunk as inert (comment, docstring, import, annotation) or control flow."""

from __future__ import annotations

import ast
import re
from collections.abc import Callable

from orchestra.tuner.meta.diff import Hunk
from orchestra.tuner.meta.runner import parse_source

COMMENT = "comment"
DOCSTRING = "docstring"
IMPORT = "import"
ANNOTATION = "annotation"

_CONTROL_FLOW = re.compile(
    r"^\s*(?:if|elif|else|for|while|try|except|finally|return|raise|match|assert|break|continue)\b"
)


def revert_hunk_text(head_text: str, hunk: Hunk) -> str:
    lines = head_text.splitlines()
    start = hunk.new_start if hunk.new_count == 0 else hunk.new_start - 1
    lines[start : start + hunk.new_count] = list(hunk.removed)
    return "\n".join(lines) + "\n"


def inert_kind(head_text: str, hunk: Hunk) -> str | None:
    """Name the inert class of ``hunk``, or ``None`` when it changes behaviour."""
    reverted = revert_hunk_text(head_text, hunk)
    for kind, strip in _STRIPPERS:
        before = _dump(head_text, strip)
        after = _dump(reverted, strip)
        if before is None or after is None:
            return None
        if before == after:
            return kind
    return None


def is_control_flow(hunk: Hunk) -> bool:
    changed = [line.text for line in hunk.added] + list(hunk.removed)
    return any(_CONTROL_FLOW.match(line) for line in changed)


def _dump(text: str, strip: Callable[[ast.Module], ast.Module]) -> str | None:
    tree = parse_source(text)
    return None if tree is None else ast.dump(strip(tree))


def _identity(tree: ast.Module) -> ast.Module:
    return tree


def _strip_docstrings(tree: ast.Module) -> ast.Module:
    result = _DocstringStripper().visit(tree)
    assert isinstance(result, ast.Module)
    return result


def _strip_imports(tree: ast.Module) -> ast.Module:
    result = _ImportStripper().visit(tree)
    assert isinstance(result, ast.Module)
    return result


def _strip_annotations(tree: ast.Module) -> ast.Module:
    result = _AnnotationStripper().visit(tree)
    assert isinstance(result, ast.Module)
    return result


def _is_docstring(node: ast.stmt) -> bool:
    return (
        isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, str)
    )


def _drop_docstring(body: list[ast.stmt]) -> None:
    if body and _is_docstring(body[0]):
        del body[0]


class _DocstringStripper(ast.NodeTransformer):
    def visit_Module(self, node: ast.Module) -> ast.Module:
        self.generic_visit(node)
        _drop_docstring(node.body)
        return node

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.ClassDef:
        self.generic_visit(node)
        _drop_docstring(node.body)
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        self.generic_visit(node)
        _drop_docstring(node.body)
        return node

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AsyncFunctionDef:
        self.generic_visit(node)
        _drop_docstring(node.body)
        return node


class _ImportStripper(ast.NodeTransformer):
    def visit_Import(self, node: ast.Import) -> None:
        del node

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        del node


class _AnnotationStripper(ast.NodeTransformer):
    def visit_arg(self, node: ast.arg) -> ast.arg:
        node.annotation = None
        return node

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        node.returns = None
        self.generic_visit(node)
        return node

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AsyncFunctionDef:
        node.returns = None
        self.generic_visit(node)
        return node

    def visit_AnnAssign(self, node: ast.AnnAssign) -> ast.Assign | None:
        if node.value is None:
            return None
        return ast.Assign(targets=[node.target], value=node.value)


_STRIPPERS: tuple[tuple[str, Callable[[ast.Module], ast.Module]], ...] = (
    (COMMENT, _identity),
    (DOCSTRING, _strip_docstrings),
    (IMPORT, _strip_imports),
    (ANNOTATION, _strip_annotations),
)
