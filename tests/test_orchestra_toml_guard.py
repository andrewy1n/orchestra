from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
MATCHER_REL = "orchestra/conductor/verification/review/path_match.py"
HOOK_FILES = (
    ".claude/hooks/gate_file_guard.py",
    ".claude/gate-protected-paths.txt",
    MATCHER_REL,
    ".githooks/pre-commit",
)


@pytest.fixture
def guarded_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    subprocess.run(["git", "-C", str(root), "init", "-q"], capture_output=True, check=True)
    subprocess.run(
        ["git", "-C", str(root), "config", "core.hooksPath", ".githooks"],
        capture_output=True,
        check=True,
    )
    for rel in HOOK_FILES:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text((REPO_ROOT / rel).read_text())
    return root


def run_hook(root: Path, tool: str, path: str) -> dict[str, str]:
    payload = {"tool_name": tool, "tool_input": {"file_path": path}}
    result = subprocess.run(
        [sys.executable, str(root / ".claude" / "hooks" / "gate_file_guard.py")],
        input=json.dumps(payload),
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip(), "hook allowed the edit"
    return json.loads(result.stdout)["hookSpecificOutput"]


@pytest.mark.parametrize("tool", ["Edit", "Write", "MultiEdit"])
@pytest.mark.parametrize("path", ["orchestra.toml", "./orchestra.toml", "ABSOLUTE"])
def test_orchestra_toml_edit_is_refused(guarded_repo: Path, tool: str, path: str) -> None:
    target = str(guarded_repo / "orchestra.toml") if path == "ABSOLUTE" else path
    output = run_hook(guarded_repo, tool, target)
    assert output["permissionDecision"] == "deny"
    assert "protected gate file" in output["permissionDecisionReason"]
