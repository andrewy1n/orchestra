from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
LIST_FILE = ROOT / ".claude" / "gate-protected-paths.txt"
MATCHER_FILE = ROOT / "orchestra" / "conductor" / "verification" / "review" / "path_match.py"
PRE_COMMIT = ROOT / ".githooks" / "pre-commit"
BYPASS = re.compile(
    r"GATE_FILES_APPROVED|--no-verify|(?i:core\.hookspath)|git\s+commit\b[^|;&\n]*\s-[A-Za-z]*n"
)
FILE_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})


def load_matcher() -> ModuleType:
    spec = importlib.util.spec_from_file_location("path_match", MATCHER_FILE)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def relative(path: str, cwd: Path) -> str:
    resolved = Path(os.path.normpath(cwd / path))
    try:
        return resolved.relative_to(ROOT).as_posix()
    except ValueError:
        return path


def refused_paths(payload: dict[str, object], globs: list[str], matcher: ModuleType) -> list[str]:
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if tool not in FILE_TOOLS or not isinstance(tool_input, dict):
        return []
    path = tool_input.get("notebook_path" if tool == "NotebookEdit" else "file_path")
    if not isinstance(path, str):
        return []
    return [path] if matcher.is_protected(relative(path, ROOT), globs) else []


def deny(reason: str) -> None:
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        )
    )


def refusal(path: str) -> str:
    return (
        f"{path} is a protected gate file. Do not write it. "
        "Ask the user to make or approve this change."
    )


def hook_installed() -> bool:
    if not PRE_COMMIT.exists():
        raise FileNotFoundError(f"{PRE_COMMIT.relative_to(ROOT)} is missing")
    result = subprocess.run(
        ["git", "-C", str(ROOT), "config", "--get", "core.hooksPath"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip() == ".githooks"


def allowed_patterns() -> list[str]:
    branch = subprocess.run(
        ["git", "-C", str(ROOT), "branch", "--show-current"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    if not branch:
        raise RuntimeError("current branch is unknown")
    result = subprocess.run(
        ["orchestra", "declared-paths", "--branch", branch, "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"orchestra declared-paths exited {result.returncode}")
    allowed = json.loads(result.stdout)["allowed"]
    if not isinstance(allowed, list) or not all(isinstance(item, str) for item in allowed):
        raise TypeError("allowed is not a list of strings")
    return allowed


def check() -> None:
    text = sys.stdin.read()
    if not text.strip():
        raise ValueError("stdin is empty")
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise TypeError("payload is not a JSON object")
    if payload.get("tool_name") == "Bash":
        tool_input = payload.get("tool_input")
        command = tool_input.get("command") if isinstance(tool_input, dict) else None
        if isinstance(command, str) and BYPASS.search(command):
            deny(
                "This command skips or self-approves the gate-file check. The user must approve it."
            )
        return
    if payload.get("tool_name") in FILE_TOOLS and not hook_installed():
        deny(
            "The gate-file pre-commit hook is not installed. "
            "Ask the user to run once: git config core.hooksPath .githooks, then retry."
        )
        return
    matcher = load_matcher()
    globs = matcher.load_patterns(LIST_FILE.read_text())
    refused = refused_paths(payload, globs, matcher)
    if not refused:
        return
    try:
        allowed = allowed_patterns()
    except Exception as error:
        deny(
            f"gate_file_guard failed closed: {type(error).__name__}: {error}. {refusal(refused[0])}"
        )
        return
    for path in refused:
        if not matcher.is_protected(relative(path, ROOT), allowed):
            deny(refusal(path))
            return


def main() -> int:
    try:
        check()
    except Exception as error:
        deny(f"gate_file_guard failed closed: {type(error).__name__}: {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
