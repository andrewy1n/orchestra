import ast
import json
from collections.abc import Collection, Mapping
from pathlib import Path

from tests.guard_scan import GuardScanError, scan_python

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
        return called_name(receiver) == RECORD_PAYLOAD or is_payload_get(receiver)
    if isinstance(receiver, ast.Subscript):
        return is_payload_key(receiver.slice)
    if isinstance(receiver, ast.Name):
        name = receiver.id
    elif isinstance(receiver, ast.Attribute):
        name = receiver.attr
    else:
        return False
    return name == PAYLOAD or name.endswith("_payload")


def is_payload_key(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value == PAYLOAD


def is_payload_get(call: ast.Call) -> bool:
    func = call.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "get"
        and bool(call.args)
        and is_payload_key(call.args[0])
    )


def is_read(node: ast.AST) -> bool:
    if isinstance(node, ast.Call):
        if called_name(node) == RECORD_PAYLOAD:
            return True
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr == "get":
            return is_payload_get(node) or is_payload_receiver(func.value)
        return False
    if isinstance(node, ast.Attribute):
        return node.attr == PAYLOAD and isinstance(node.ctx, ast.Load)
    if isinstance(node, ast.AugAssign):
        target = node.target
        return isinstance(target, ast.Subscript) and is_payload_receiver(target.value)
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


def load_baseline(path: Path) -> dict[str, int]:
    try:
        data: object = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as error:
        raise GuardScanError(f"cannot read baseline {path}: {error}") from error
    except json.JSONDecodeError as error:
        raise GuardScanError(f"invalid JSON in baseline {path}: {error}") from error
    if not isinstance(data, dict):
        raise GuardScanError(f"baseline {path} must be a JSON object")
    baseline: dict[str, int] = {}
    for key, value in data.items():
        if not isinstance(key, str):
            raise GuardScanError(f"baseline {path} has a non-string key")
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise GuardScanError(f"baseline {path} entry {key} must be a positive integer")
        baseline[key] = value
    return baseline


def ratchet_failures(counts: Mapping[str, int], baseline: Mapping[str, int]) -> list[str]:
    return sorted(
        f"{path} has {count} direct payload reads, baseline {baseline.get(path, 0)}"
        for path, count in counts.items()
        if count > baseline.get(path, 0)
    )


def ratchet_notes(counts: Mapping[str, int], baseline: Mapping[str, int]) -> list[str]:
    notes = [
        f"{path} has {count} direct payload reads, baseline {baseline[path]}: "
        f"lower the baseline to {count}"
        for path, count in counts.items()
        if count < baseline.get(path, count)
    ]
    notes.extend(
        f"stale baseline entry {path}: remove it" for path in baseline if path not in counts
    )
    return sorted(notes)
