"""Collect the test functions and classes a module defines."""

from __future__ import annotations

import ast

FuncDef = ast.FunctionDef | ast.AsyncFunctionDef
TestDef = FuncDef | ast.ClassDef


def collect_tests(tree: ast.Module | None) -> dict[str, TestDef]:
    found: dict[str, TestDef] = {}
    if tree is None:
        return found
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            if node.name.startswith("test_"):
                found[node.name] = node
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            found[node.name] = node
            for item in node.body:
                if isinstance(
                    item, ast.FunctionDef | ast.AsyncFunctionDef
                ) and item.name.startswith("test_"):
                    found[f"{node.name}::{item.name}"] = item
    return found
