import ast
from collections.abc import Collection
from pathlib import Path

from tests.guard_scan import scan_python

RECORD_PAYLOAD = "record_payload"
PAYLOAD = "payload"


def called_name(call: ast.Call) -> str | None:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def is_payload_receiver(receiver: ast.expr) -> bool:
    if isinstance(receiver, ast.Call):
        return called_name(receiver) == RECORD_PAYLOAD
    if isinstance(receiver, ast.Name):
        name = receiver.id
    elif isinstance(receiver, ast.Attribute):
        name = receiver.attr
    else:
        return False
    return name == PAYLOAD or name.endswith("_payload")


def is_payload_key(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value == PAYLOAD


def is_read(node: ast.AST) -> bool:
    if isinstance(node, ast.Call):
        if called_name(node) == RECORD_PAYLOAD:
            return True
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "get":
            first_is_payload = bool(node.args) and is_payload_key(node.args[0])
            return first_is_payload or is_payload_receiver(func.value)
        return False
    if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
        return is_payload_key(node.slice) or is_payload_receiver(node.value)
    return False


def direct_reads(tree: ast.AST) -> int:
    return sum(1 for node in ast.walk(tree) if is_read(node))


def count_reads(root: Path, readers: Collection[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for relative, tree in scan_python(root, ["orchestra"]):
        key = relative.as_posix()
        if key in readers:
            continue
        count = direct_reads(tree)
        if count >= 1:
            counts[key] = count
    return counts
