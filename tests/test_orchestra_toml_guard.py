from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
HOOK = REPO_ROOT / ".claude" / "hooks" / "gate_file_guard.py"


def run_hook(tool: str, path: str) -> dict[str, str]:
    payload = {"tool_name": tool, "tool_input": {"file_path": path}}
    result = subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(payload),
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip(), "hook allowed the edit"
    return json.loads(result.stdout)["hookSpecificOutput"]


@pytest.mark.parametrize("tool", ["Edit", "Write", "MultiEdit"])
@pytest.mark.parametrize(
    "path", ["orchestra.toml", "./orchestra.toml", str(REPO_ROOT / "orchestra.toml")]
)
def test_orchestra_toml_edit_is_refused(tool: str, path: str) -> None:
    output = run_hook(tool, path)
    assert output["permissionDecision"] == "deny"
    assert "protected gate file" in output["permissionDecisionReason"]
