from __future__ import annotations

import ast
from pathlib import Path

import pytest

from tests.guard_scan import scan_python

ROOT = Path(__file__).resolve().parents[1]
GIT_CLIENT = ROOT / "orchestra" / "tools" / "git.py"


def _passes_rev_parse_head(call: ast.Call) -> bool:
    literals = {arg.value for arg in call.args if isinstance(arg, ast.Constant)}
    return {"rev-parse", "HEAD"} <= literals


def test_commit_reads_use_git_head() -> None:
    offenders = []
    for base in (ROOT / "orchestra", ROOT / "dashboard" / "backend"):
        for path in sorted(base.rglob("*.py")):
            if path == GIT_CLIENT:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and _passes_rev_parse_head(node):
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert offenders == []


def _string_literals(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        node.value
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    }


def test_root_reads_use_git_root() -> None:
    offenders = []
    for base in (ROOT / "orchestra", ROOT / "dashboard" / "backend"):
        for path in sorted(base.rglob("*.py")):
            if path == GIT_CLIENT:
                continue
            if "--show-toplevel" in _string_literals(path):
                offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []


def _defined_functions(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}


def _called_attributes(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return {
        node.func.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }


def test_wave_and_close_use_primary_checkout() -> None:
    wave = ROOT / "orchestra" / "conductor" / "tasks" / "wave.py"
    close = ROOT / "orchestra" / "conductor" / "phases" / "progress" / "close.py"
    offenders = []
    for base in (ROOT / "orchestra", ROOT / "dashboard" / "backend"):
        for path in sorted(base.rglob("*.py")):
            if path == GIT_CLIENT:
                continue
            if any("--git-common-dir" in lit for lit in _string_literals(path)):
                offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []
    assert not {"repo_root", "worktree_root"} & _defined_functions(wave)
    assert "primary_checkout" not in _defined_functions(close)
    assert "primary_checkout" in _called_attributes(
        ROOT / "orchestra" / "conductor" / "cli" / "wave_commands.py"
    )
    assert "primary_checkout" in _called_attributes(ROOT / "orchestra" / "stage" / "hooks.py")


GIT_LITERALS = frozenset({"rev-parse", "merge-base", "--show-toplevel"})


def _is_git_literal(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return node.value in GIT_LITERALS
    if isinstance(node, (ast.List, ast.Tuple)):
        return any(_is_git_literal(element) for element in node.elts)
    return False


def _is_git_argv(node: ast.List | ast.Tuple) -> bool:
    constants = [e.value for e in node.elts if isinstance(e, ast.Constant)]
    return "git" in constants and any(value in GIT_LITERALS for value in constants)


def _subcommand_calls(tree: ast.Module) -> list[int]:
    lines = {
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and any(_is_git_literal(arg) for arg in node.args)
    }
    lines.update(
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, (ast.List, ast.Tuple)) and _is_git_argv(node)
    )
    return sorted(lines)


def _structural_offenders(root: Path) -> list[str]:
    offenders = []
    for rel, tree in scan_python(root, ("orchestra", "dashboard/backend")):
        if rel == Path("orchestra/tools/git.py"):
            continue
        offenders.extend(f"{rel}:{line}" for line in _subcommand_calls(tree))
    return offenders


def test_structural_check_fails_on_seeded_call(tmp_path: Path) -> None:
    seeded = tmp_path / "orchestra" / "seeded.py"
    seeded.parent.mkdir(parents=True)
    (tmp_path / "dashboard" / "backend").mkdir(parents=True)
    seeded.write_text('git.run("rev-parse", "HEAD")\n', encoding="utf-8")
    assert _structural_offenders(tmp_path) == ["orchestra/seeded.py:1"]


def test_structural_check_passes_on_tree() -> None:
    assert _structural_offenders(ROOT) == []


@pytest.mark.parametrize(
    "call",
    [
        'subprocess.run(["git", "rev-parse", "HEAD"])',
        'subprocess.run(["git", "merge-base", "main", "HEAD"])',
        'subprocess.run(["git", "rev-parse", "--show-toplevel"])',
        'subprocess.check_output(("git", "rev-parse", "HEAD"))',
    ],
)
def test_bypass_git_command_in_a_list_literal_is_flagged(tmp_path: Path, call: str) -> None:
    seeded = tmp_path / "orchestra" / "seeded.py"
    seeded.parent.mkdir(parents=True)
    (tmp_path / "dashboard" / "backend").mkdir(parents=True)
    seeded.write_text(f"import subprocess\n{call}\n", encoding="utf-8")
    assert _structural_offenders(tmp_path) == ["orchestra/seeded.py:2"]


def test_structural_check_missing_root_and_skipped_parts_fails_on_missing_backend(
    tmp_path: Path,
) -> None:
    from tests.guard_scan import GuardScanError

    (tmp_path / "orchestra").mkdir()
    with pytest.raises(GuardScanError):
        _structural_offenders(tmp_path)


def _seed_and_scan(tmp_path: Path, body: str) -> list[str]:
    seeded = tmp_path / "orchestra" / "seeded.py"
    seeded.parent.mkdir(parents=True)
    (tmp_path / "dashboard" / "backend").mkdir(parents=True)
    seeded.write_text(body, encoding="utf-8")
    return _structural_offenders(tmp_path)


def test_bypass_list_argv_assigned_before_the_call_is_flagged_prebuilt_argv_and_placed_roots(
    tmp_path: Path,
) -> None:
    offenders = _seed_and_scan(
        tmp_path, 'cmd = ["git", "rev-parse", "HEAD"]\nsubprocess.run(cmd)\n'
    )
    assert offenders == ["orchestra/seeded.py:1"]


def test_bypass_tuple_argv_assigned_before_the_call_is_flagged_prebuilt_argv_and_placed_roots(
    tmp_path: Path,
) -> None:
    offenders = _seed_and_scan(
        tmp_path, 'cmd = ("git", "merge-base", "a", "b")\nsubprocess.run(cmd)\n'
    )
    assert offenders == ["orchestra/seeded.py:1"]


@pytest.mark.parametrize("literal", ['["ls", "-l"]', '["git", "status"]'])
def test_list_without_git_and_a_git_subcommand_passes_prebuilt_argv_and_placed_roots(
    tmp_path: Path, literal: str
) -> None:
    assert _seed_and_scan(tmp_path, f"cmd = {literal}\nsubprocess.run(cmd)\n") == []
