"""Keep the built-in rule reads in sync with orchestra/canon/validation-reach.md."""

from __future__ import annotations

import ast
import inspect
import textwrap
from collections.abc import Callable
from types import FunctionType, ModuleType

from orchestra.canon.validation import _rule_plugins

READ_PRIMITIVES = frozenset(
    {"field_value", "referrers", "resolve_subject", "record_payload", "get_record"}
)


def _literal_key(node: ast.expr) -> str:
    assert isinstance(node, ast.Constant) and isinstance(node.value, str), ast.unparse(node)
    return node.value


def _record_types(node: ast.expr, names: dict[str, ast.expr], scope: dict[str, object]) -> set[str]:
    if isinstance(node, ast.Name) and node.id in names:
        return _record_types(names[node.id], names, scope)
    if isinstance(node, ast.Tuple):
        return {value for item in node.elts for value in _record_types(item, names, scope)}
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    assert isinstance(node, ast.Name), ast.unparse(node)
    value = scope.get(node.id)
    assert isinstance(value, str), f"record type {ast.unparse(node)} is not a module constant"
    return {value}


def _reads(source: ModuleType | FunctionType) -> set[tuple[str, ...]]:
    scope: dict[str, object] = (
        vars(source) if isinstance(source, ModuleType) else source.__globals__
    )
    tree = ast.parse(textwrap.dedent(inspect.getsource(source)))
    loops = {
        node.target.id: node.iter
        for node in ast.walk(tree)
        if isinstance(node, ast.comprehension) and isinstance(node.target, ast.Name)
    }
    reads: set[tuple[str, ...]] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
            # Type annotations are visited as well as executable expressions.
            if isinstance(node.value, ast.Name) and node.value.id in {
                "Callable",
                "list",
                "Sequence",
                "set",
            }:
                continue
            reads.add(("record", _literal_key(node.slice)))
        if not isinstance(node, ast.Call) or not node.args:
            continue
        if isinstance(node.func, ast.Attribute) and node.func.attr == "get":
            if isinstance(node.func.value, ast.Name) and node.func.value.id == "sections":
                continue  # A section name is a lookup in the parsed body.
            reads.add(("record", _literal_key(node.args[0])))
        if isinstance(node.func, ast.Name) and node.func.id == "get_record":
            reads.add(("get_record",))
        if isinstance(node.func, ast.Name) and node.func.id == "field_value":
            reads.add((node.func.id, _literal_key(node.args[1])))
        if isinstance(node.func, ast.Name) and node.func.id == "referrers":
            for record_type in _record_types(node.args[0], loops, scope):
                reads.add((node.func.id, record_type, _literal_key(node.args[1])))
        if isinstance(node.func, ast.Name) and node.func.id == "resolve_subject":
            for record_type in _record_types(node.args[0], loops, scope):
                reads.add((node.func.id, record_type))
    return reads


def _follows_into_rule_helper(function: FunctionType) -> bool:
    module = function.__module__
    return (
        module.startswith("orchestra.")
        and not module.startswith(("orchestra.canon", "orchestra.tools"))
        and function.__name__ not in READ_PRIMITIVES
    )


def _called_helpers(
    source: ModuleType | FunctionType, follow: Callable[[FunctionType], bool]
) -> set[FunctionType]:
    scope: dict[str, object] = (
        vars(source) if isinstance(source, ModuleType) else source.__globals__
    )
    tree = ast.parse(textwrap.dedent(inspect.getsource(source)))
    helpers: set[FunctionType] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        target: object = None
        if isinstance(node.func, ast.Name):
            target = scope.get(node.func.id)
        elif isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
            owner = scope.get(node.func.value.id)
            if isinstance(owner, ModuleType):
                target = getattr(owner, node.func.attr, None)
        if isinstance(target, FunctionType) and follow(target):
            helpers.add(target)
    return helpers


def _reach(
    source: ModuleType | FunctionType,
    follow: Callable[[FunctionType], bool] = _follows_into_rule_helper,
) -> set[tuple[str, ...]]:
    reads: set[tuple[str, ...]] = set()
    seen: set[ModuleType | FunctionType] = set()
    pending: list[ModuleType | FunctionType] = [source]
    while pending:
        current = pending.pop()
        if current in seen:
            continue
        seen.add(current)
        reads |= _reads(current)
        pending.extend(_called_helpers(current, follow))
    return reads


def _imported_helper_read(record: dict) -> object:
    return record["escaped_field"]


def _rule_with_imported_helper(record: dict) -> object:
    return _imported_helper_read(record)


def test_reach_follows_calls_into_helpers() -> None:
    assert ("record", "escaped_field") not in _reads(_rule_with_imported_helper)
    assert ("record", "escaped_field") in _reach(_rule_with_imported_helper, lambda _: True)


def test_builtin_rule_reads_match_the_reach_audit() -> None:
    expected: dict[str, set[tuple[str, ...]]] = {
        "composer.rules": {
            ("record", "lifecycle_state"),
            ("record", "record_type"),
            ("record", "subject"),
            ("record", "body"),
            ("field_value", "area"),
            ("field_value", "artifact_pins"),
            ("field_value", "dismissed_reason"),
            ("field_value", "effort"),
            ("field_value", "kind"),
            ("field_value", "labels"),
            ("field_value", "milestone"),
            ("field_value", "phase"),
            ("field_value", "replaced_by"),
            ("field_value", "status"),
            ("referrers", "composer:idea", "area"),
            ("referrers", "composer:placement", "area"),
            ("referrers", "composer:product-item", "area"),
            ("resolve_subject", "composer:area"),
        },
        "conductor.rules": {
            ("field_value", "area"),
            ("field_value", "duplicate_of"),
            ("field_value", "effort"),
            ("field_value", "exception"),
            ("field_value", "exception_approved_by"),
            ("field_value", "recurrence_of"),
            ("field_value", "regression_test"),
            ("field_value", "repairs"),
            ("field_value", "repro"),
            ("field_value", "resolution"),
            ("field_value", "resolution_reason"),
            ("field_value", "result"),
            ("field_value", "source"),
            ("field_value", "title"),
            ("record", "body"),
            ("record", "id"),
            ("record", "lifecycle_state"),
            ("record", "record_type"),
            ("record", "relationships"),
            ("record", "subject"),
            ("record", "supersedes"),
            ("get_record",),
            ("referrers", "score:phase", "repairs"),
            ("resolve_subject", "score:repair"),
        },
        "tuner.rules": {
            ("record", "record_type"),
            ("field_value", "criterion_id"),
            ("field_value", "phase"),
        },
    }
    actual: dict[str, set[tuple[str, ...]]] = {}
    for prepared in _rule_plugins():
        if prepared.copy_inputs:
            continue
        assert callable(prepared.plugin)
        module = inspect.getmodule(prepared.plugin)
        assert module is not None
        actual[prepared.plugin_id] = _reach(module)
    assert actual == expected
