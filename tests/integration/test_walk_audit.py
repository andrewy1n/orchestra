from __future__ import annotations

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

from orchestra.conductor.briefs.producers import CANON_WRITE_VERBS, BriefCommand, brief_commands
from orchestra.conductor.phases.progress.gate_inputs import GATE_INPUTS
from tests.integration import walk_support
from tests.integration.walk_support import UnnamedCommand, build_world

HERE = Path(__file__).parent
WALK_FILES = (HERE / "test_workflow_walk.py", HERE / "test_workflow_playbooks.py")
GATE_TYPES = frozenset(
    record_type for gate in GATE_INPUTS.values() for record_type in gate.record_types
)
BRIEF_PATH = "command"


def _literals(call: ast.Call) -> list[str]:
    return [
        arg.value
        for arg in call.args
        if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
    ]


def _is_fixture(node: ast.AST) -> bool:
    if not isinstance(node, ast.FunctionDef):
        return False
    for decorator in node.decorator_list:
        target = decorator.func if isinstance(decorator, ast.Call) else decorator
        if isinstance(target, ast.Attribute) and target.attr == "fixture":
            return True
    return False


def _method(call: ast.Call) -> str:
    return call.func.attr if isinstance(call.func, ast.Attribute) else ""


def _batch_entry(node: ast.Dict) -> tuple[str, str] | None:
    entry = {
        key.value: value.value
        for key, value in zip(node.keys, node.values, strict=True)
        if isinstance(key, ast.Constant)
        and isinstance(value, ast.Constant)
        and isinstance(key.value, str)
    }
    verb, record_type = entry.get("op"), entry.get("type")
    if verb in CANON_WRITE_VERBS and record_type in GATE_TYPES:
        return str(verb), str(record_type)
    return None


def _apply_calls(scope: ast.AST) -> list[ast.Call]:
    return [
        node
        for node in ast.walk(scope)
        if isinstance(node, ast.Call) and _literals(node)[:2] == ["canon", "apply"]
    ]


def _direct_writes(path: Path) -> Iterator[tuple[int, str, str]]:
    return _direct_writes_in(path.read_text(encoding="utf-8"))


def _direct_writes_in(source: str) -> Iterator[tuple[int, str, str]]:
    tree = ast.parse(source)
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}

    def enclosing(node: ast.AST) -> list[ast.AST]:
        chain: list[ast.AST] = []
        while node in parents:
            node = parents[node]
            chain.append(node)
        return chain

    for node in ast.walk(tree):
        chain = enclosing(node)
        if any(_is_fixture(parent) for parent in chain):
            continue
        if isinstance(node, ast.Dict):
            entry = _batch_entry(node)
            if entry is None:
                continue
            scope = next((p for p in chain if isinstance(p, ast.FunctionDef)), tree)
            applies = _apply_calls(scope)
            if not applies or any(_method(call) != BRIEF_PATH for call in applies):
                yield node.lineno, f"apply {entry[0]}", entry[1]
            continue
        if not isinstance(node, ast.Call):
            continue
        words = _literals(node)
        method = _method(node)
        if method == BRIEF_PATH:
            continue
        if method == "create" and words and words[0] in GATE_TYPES:
            yield node.lineno, "create", words[0]
            continue
        if "canon" not in words:
            continue
        rest = words[words.index("canon") + 1 :]
        if not rest or rest[0] not in CANON_WRITE_VERBS or "--type" not in rest:
            continue
        position = rest.index("--type") + 1
        if position < len(rest) and rest[position] in GATE_TYPES:
            yield node.lineno, rest[0], rest[position]


def test_walk_commands_named_by_brief(tmp_path: Path):
    world = build_world(tmp_path)
    world.step = "spec"
    named = [command.argv for command in brief_commands("spec")]
    assert ("canon", "validate") in named
    unnamed = (
        "canon", "create", "--type", "conductor:execution-report", "--subject", "seeded",
        "--payload", "{}",
    )  # fmt: skip
    assert unnamed not in named
    with pytest.raises(UnnamedCommand):
        world.run(*unnamed)
    with pytest.raises(UnnamedCommand):
        world.run("orchestra", "wave", "start", "seeded-phase")
    assert world.run("canon", "validate").returncode == 0


def _seed(monkeypatch: pytest.MonkeyPatch, *commands: tuple[str, ...]) -> None:
    seeded = tuple(BriefCommand(argv, "seeded", 1) for argv in commands)
    monkeypatch.setattr(walk_support, "step_commands", lambda step: seeded)


@pytest.mark.parametrize("verb", ["create", "update", "supersede"])
def test_named_by_brief_is_exact_for_untyped_canon_writes(
    monkeypatch: pytest.MonkeyPatch, verb: str
) -> None:
    _seed(monkeypatch, ("canon", verb))
    assert not walk_support.named_by_brief("seeded", ("canon", verb, "--type", "score:goal"))
    assert not walk_support.named_by_brief("seeded", ("canon", verb, "--type", "conductor:x"))


def test_named_by_brief_is_exact_for_orchestra_command_paths(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed(monkeypatch, ("orchestra", "task", "land"))
    assert walk_support.named_by_brief("seeded", ("orchestra", "task", "land"))
    assert not walk_support.named_by_brief("seeded", ("orchestra", "task", "redispatch"))
    _seed(monkeypatch, ("orchestra", "task"))
    assert not walk_support.named_by_brief("seeded", ("orchestra", "task", "land"))


def test_no_direct_gate_input_writes():
    found = [
        f"{path.name}:{line} canon {verb} {record_type}"
        for path in WALK_FILES
        for line, verb, record_type in _direct_writes(path)
    ]
    assert not found, "direct gate-input writes outside the brief path:\n" + "\n".join(found)


def test_audit_flags_seeded_direct_write():
    gate_type = sorted(GATE_TYPES)[0]
    direct_create = f"""
def test_case(world):
    world.run("canon", "create", "--type", "{gate_type}", "--subject", "s")
"""
    batch_apply = f"""
def test_case(world):
    batch = [{{"op": "create", "type": "{gate_type}"}}]
    world.run("canon", "apply", batch)
"""
    through_command = f"""
def test_case(world):
    world.command("canon", "create", "--type", "{gate_type}", "--subject", "s")
"""
    in_fixture = f"""
import pytest

@pytest.fixture
def seeded(world):
    world.run("canon", "create", "--type", "{gate_type}", "--subject", "s")
"""
    assert [w[1:] for w in _direct_writes_in(direct_create)] == [("create", gate_type)]
    assert [w[1:] for w in _direct_writes_in(batch_apply)] == [("apply create", gate_type)]
    assert list(_direct_writes_in(through_command)) == []
    assert list(_direct_writes_in(in_fixture)) == []
