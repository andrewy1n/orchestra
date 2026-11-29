from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
HOOK = REPO_ROOT / ".claude" / "hooks" / "gate_file_guard.py"
LIST_FILE = REPO_ROOT / ".claude" / "gate-protected-paths.txt"

PROTECTED = "tests/foreign_payload_allowlist.txt"


def run_hook(payload: dict[str, object]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(payload),
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def run_raw(stdin: str, hook: Path = HOOK) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(hook)],
        input=stdin,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def decision(payload: dict[str, object]) -> dict[str, str] | None:
    result = run_hook(payload)
    assert result.returncode == 0, result.stderr
    if not result.stdout.strip():
        return None
    return json.loads(result.stdout)["hookSpecificOutput"]


def file_tool(tool: str, path: str) -> dict[str, object]:
    key = "notebook_path" if tool == "NotebookEdit" else "file_path"
    return {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": {key: path}}


def is_denied(payload: dict[str, object]) -> bool:
    out = decision(payload)
    return out is not None and out["permissionDecision"] == "deny"


@pytest.mark.parametrize("tool", ["Edit", "Write", "MultiEdit", "NotebookEdit"])
@pytest.mark.parametrize(
    "path",
    [
        PROTECTED,
        ".semgrep/blocking/processes.yml",
        "tests/test_lint_config_guard.py",
        "tests/test_semgrep_rules.py",
        ".claude/settings.json",
    ],
)
def test_edit_write_refused(tool: str, path: str) -> None:
    assert is_denied(file_tool(tool, path))


def test_edit_write_refused_for_absolute_path() -> None:
    assert is_denied(file_tool("Edit", str(REPO_ROOT / PROTECTED)))


def test_edit_write_unprotected_path_allowed() -> None:
    assert decision(file_tool("Edit", "orchestra/cli.py")) is None


def test_refusal_names_path() -> None:
    out = decision(file_tool("Write", PROTECTED))
    assert out is not None
    assert out["hookEventName"] == "PreToolUse"
    assert PROTECTED in out["permissionDecisionReason"]


def test_refusal_asks_user() -> None:
    out = decision(file_tool("Write", PROTECTED))
    assert out is not None
    assert "ask the user" in out["permissionDecisionReason"].lower()


@pytest.mark.parametrize(
    ("read", "write"),
    [
        (file_tool("Read", PROTECTED), file_tool("Write", PROTECTED)),
        (
            {
                "hook_event_name": "PreToolUse",
                "tool_name": "Grep",
                "tool_input": {"pattern": "x", "path": PROTECTED},
            },
            file_tool("Edit", PROTECTED),
        ),
    ],
)
def test_reads_allowed(read: dict[str, object], write: dict[str, object]) -> None:
    assert decision(read) is None
    assert is_denied(write)


def test_single_list_file() -> None:
    assert LIST_FILE.is_file()
    lists = sorted(p.name for p in (REPO_ROOT / ".claude").glob("*protected*"))
    assert lists == [LIST_FILE.name]


def test_single_list_file_seeds_protected_paths() -> None:
    patterns = {
        line.strip()
        for line in LIST_FILE.read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }
    assert {
        ".semgrep/**",
        PROTECTED,
        "tests/test_subprocess_rule.py",
        "tests/test_*_guard.py",
        "tests/test_semgrep_rules.py",
    } <= patterns


@pytest.mark.parametrize("tool", ["Edit", "Write"])
def test_list_file_protected(tool: str) -> None:
    assert is_denied(file_tool(tool, ".claude/gate-protected-paths.txt"))


def test_list_file_protected_hook_and_settings() -> None:
    assert is_denied(file_tool("Edit", ".claude/hooks/gate_file_guard.py"))
    assert is_denied(file_tool("Edit", ".claude/settings.json"))


def test_stdin_entry_point_fails_closed_on_empty_input() -> None:
    result = run_raw("")
    assert result.returncode == 0
    out = json.loads(result.stdout)["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny"
    assert "empty" in out["permissionDecisionReason"].lower()


def test_stdin_entry_point_emits_json_on_deny() -> None:
    result = run_hook(file_tool("Edit", PROTECTED))
    assert result.returncode == 0
    out = json.loads(result.stdout)["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny"


def denial_reason(result: subprocess.CompletedProcess[str]) -> str:
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout)["hookSpecificOutput"]
    assert out["permissionDecision"] == "deny"
    return out["permissionDecisionReason"].lower()


@pytest.mark.parametrize(
    ("stdin", "named"),
    [
        ("{not json", "json"),
        ("[1, 2]", "object"),
        ('"text"', "object"),
    ],
)
def test_fails_closed_on_bad_input(stdin: str, named: str) -> None:
    assert named in denial_reason(run_raw(stdin))


@pytest.fixture
def sandbox_hook(tmp_path: Path) -> Path:
    hook = tmp_path / ".claude" / "hooks" / "gate_file_guard.py"
    matcher = tmp_path / "orchestra" / "conductor" / "verification" / "review" / "path_match.py"
    hook.parent.mkdir(parents=True)
    matcher.parent.mkdir(parents=True)
    hook.write_text(HOOK.read_text())
    matcher.write_text(
        (
            REPO_ROOT / "orchestra" / "conductor" / "verification" / "review" / "path_match.py"
        ).read_text()
    )
    return hook


def test_fails_closed_on_missing_list_file(sandbox_hook: Path) -> None:
    reason = denial_reason(run_raw(json.dumps(file_tool("Edit", "x.py")), sandbox_hook))
    assert "gate-protected-paths.txt" in reason


def test_fails_closed_on_unreadable_list_file(sandbox_hook: Path) -> None:
    (sandbox_hook.parents[1] / "gate-protected-paths.txt").mkdir()
    reason = denial_reason(run_raw(json.dumps(file_tool("Edit", "x.py")), sandbox_hook))
    assert "gate-protected-paths.txt" in reason


MATCHER = "orchestra/conductor/verification/review/path_match.py"


@pytest.mark.parametrize("tool", ["Edit", "Write", "MultiEdit"])
def test_matcher_file_protected(tool: str) -> None:
    assert is_denied(file_tool(tool, MATCHER))


def test_notebook_path_checked() -> None:
    payload = {
        "tool_name": "NotebookEdit",
        "tool_input": {"notebook_path": PROTECTED},
    }
    assert is_denied(payload)


@pytest.mark.parametrize(
    "command",
    [
        f"echo x > {PROTECTED}",
        f"rm {PROTECTED}",
        "git commit -m x",
        "echo 'unbalanced",
        "",
    ],
)
def test_bash_payload_allowed_with_no_output(command: str) -> None:
    payload = {"tool_name": "Bash", "tool_input": {"command": command}}
    result = run_hook(payload)
    assert result.returncode == 0
    assert result.stdout == ""
