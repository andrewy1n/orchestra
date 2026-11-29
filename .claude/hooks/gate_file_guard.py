from __future__ import annotations

import importlib.util
import json
import os
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
LIST_FILE = ROOT / ".claude" / "gate-protected-paths.txt"
MATCHER_FILE = ROOT / "orchestra" / "conductor" / "verification" / "review" / "path_match.py"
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


def check() -> None:
    text = sys.stdin.read()
    if not text.strip():
        raise ValueError("stdin is empty")
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise TypeError("payload is not a JSON object")
    if payload.get("tool_name") == "Bash":
        return
    matcher = load_matcher()
    globs = matcher.load_patterns(LIST_FILE.read_text())
    for path in refused_paths(payload, globs, matcher):
        deny(
            f"{path} is a protected gate file. Do not write it. "
            "Ask the user to make or approve this change."
        )
        return


def main() -> int:
    try:
        check()
    except Exception as error:
        deny(f"gate_file_guard failed closed: {type(error).__name__}: {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
