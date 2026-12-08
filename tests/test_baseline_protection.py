from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
HOOK_REL = ".claude/hooks/gate_file_guard.py"
LIST_REL = ".claude/gate-protected-paths.txt"
MATCHER_REL = "orchestra/conductor/verification/review/path_match.py"
PRE_COMMIT_REL = ".githooks/pre-commit"
SETTINGS_REL = ".claude/settings.json"
BASELINE = ".tuner/baselines/x.json"


def matcher() -> ModuleType:
    spec = importlib.util.spec_from_file_location("path_match", REPO_ROOT / MATCHER_REL)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], capture_output=True, check=True)


def build_repo(root: Path, branch: str) -> Path:
    root.mkdir()
    git(root, "init", "-q", "-b", branch)
    git(root, "config", "core.hooksPath", ".githooks")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    for rel in (HOOK_REL, LIST_REL, MATCHER_REL, PRE_COMMIT_REL):
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text((REPO_ROOT / rel).read_text())
    return root


def undeclared_orchestra(bin_dir: Path) -> dict[str, str]:
    bin_dir.mkdir()
    body = json.dumps(
        {
            "phase": "stripe",
            "approval": "missing",
            "declared": [],
            "allowed": [],
            "always_human": [],
        }
    )
    exe = bin_dir / "orchestra"
    exe.write_text(f"#!/bin/sh\ncat <<'EOF'\n{body}\nEOF\n")
    exe.chmod(0o755)
    return {**os.environ, "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}"}


def denial_reason(
    root: Path, tool: str, tool_input: dict[str, str], env: dict[str, str] | None = None
) -> str | None:
    result = subprocess.run(
        [sys.executable, str(root / HOOK_REL)],
        input=json.dumps(
            {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input}
        ),
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    if not result.stdout.strip():
        return None
    output = json.loads(result.stdout)["hookSpecificOutput"]
    assert output["permissionDecision"] == "deny"
    return str(output["permissionDecisionReason"])


@pytest.mark.parametrize("branch", ["main", "phase/stripe"])
@pytest.mark.parametrize("absolute", [False, True])
@pytest.mark.parametrize("name", ["x.json", "nested/deeper.json"])
@pytest.mark.parametrize("tool", ["Edit", "Write"])
def test_baseline_edit_is_refused_without_declaration(
    tmp_path: Path, tool: str, name: str, absolute: bool, branch: str
) -> None:
    root = build_repo(tmp_path / "repo", branch)
    rel = f".tuner/baselines/{name}"
    path = str(root / rel) if absolute else rel
    reason = denial_reason(root, tool, {"file_path": path}, undeclared_orchestra(tmp_path / "bin"))
    assert reason is not None, "hook allowed the edit"
    assert f"{path} is a protected gate file" in reason
    assert "no blueprint declares it" in reason


def test_baseline_path_matches_the_protected_list() -> None:
    path_match = matcher()
    patterns = path_match.load_patterns((REPO_ROOT / LIST_REL).read_text())
    assert path_match.is_protected(BASELINE, patterns)


def test_baseline_commit_is_refused_by_pre_commit(tmp_path: Path) -> None:
    root = build_repo(tmp_path / "repo", "main")
    git(root, "add", ".")
    git(root, "commit", "-q", "--no-verify", "-m", "seed")
    target = root / BASELINE
    target.parent.mkdir(parents=True)
    target.write_text("{}\n")
    git(root, "add", BASELINE)
    result = subprocess.run(
        [sys.executable, str(root / PRE_COMMIT_REL)],
        cwd=root,
        env={key: value for key, value in os.environ.items() if key != "GATE_FILES_APPROVED"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1, result.stderr
    assert f"{BASELINE}: no blueprint declares it in protected_paths" in result.stderr


@pytest.mark.parametrize(
    "command",
    [
        "orchestra levels quarantine",
        "orchestra levels quarantine --level lint",
        "uv run orchestra levels  quarantine",
        "cd /repo && orchestra levels quarantine",
        "orchestra levels\tquarantine",
    ],
)
def test_quarantine_command_is_denied(tmp_path: Path, command: str) -> None:
    root = build_repo(tmp_path / "repo", "main")
    reason = denial_reason(root, "Bash", {"command": command})
    assert reason is not None, "hook allowed the command"
    assert "quarantine" in reason
    assert "user" in reason.lower()
    assert "gate-file check" not in reason


def test_quarantine_rule_leaves_other_levels_commands_allowed(tmp_path: Path) -> None:
    root = build_repo(tmp_path / "repo", "main")
    assert denial_reason(root, "Bash", {"command": "orchestra levels run"}) is None
    assert denial_reason(root, "Bash", {"command": "orchestra levels quarantine"}) is not None


def test_quarantine_hook_matcher_includes_bash() -> None:
    groups = json.loads((REPO_ROOT / SETTINGS_REL).read_text())["hooks"]["PreToolUse"]
    matched = {
        tool
        for group in groups
        if any(HOOK_REL in hook["command"] for hook in group["hooks"])
        for tool in group["matcher"].split("|")
    }
    assert {"Edit", "Write", "MultiEdit", "NotebookEdit", "Bash"} <= matched
