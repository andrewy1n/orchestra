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
QUARANTINE = re.compile(r"levels\s+quarantine")
FILE_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
BRANCH = re.compile(r"(?:phase/[^/]+|task/[^/]+/[^/]+|repair/[^/]+/r\d+/[^/]+)")
ALWAYS_HUMAN = frozenset(
    {
        ".claude/gate-protected-paths.txt",
        ".claude/hooks/gate_file_guard.py",
        ".claude/settings.json",
    }
)


def load_matcher() -> ModuleType:
    spec = importlib.util.spec_from_file_location("path_match", MATCHER_FILE)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def common_dir(tree: Path) -> Path:
    result = subprocess.run(
        ["git", "-C", str(tree), "rev-parse", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"git rev-parse failed in {tree}: {result.stderr.strip()}")
    return (tree / result.stdout.strip()).resolve()


def checkout(path: str) -> Path:
    for parent in Path(os.path.normpath(ROOT / path)).parents:
        if (parent / ".git").exists():
            return parent if common_dir(parent) == common_dir(ROOT) else ROOT
    return ROOT


def relative(path: str, tree: Path) -> str:
    resolved = Path(os.path.normpath(ROOT / path))
    try:
        return resolved.relative_to(tree).as_posix()
    except ValueError:
        return path


def target_path(payload: dict[str, object]) -> str | None:
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if tool not in FILE_TOOLS or not isinstance(tool_input, dict):
        return None
    path = tool_input.get("notebook_path" if tool == "NotebookEdit" else "file_path")
    return path if isinstance(path, str) else None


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


REASONS = {
    "always": "only the user may change it",
    "undeclared": "no blueprint declares it in protected_paths",
    "missing": "no approval covers it; declare it in the blueprint protected_paths",
    "stale": "the approval is stale; declare it in the blueprint protected_paths",
}


def refusal(path: str, why: str | None = None) -> str:
    detail = f" Reason: {why}." if why else ""
    return (
        f"{path} is a protected gate file. Do not write it.{detail} "
        "Ask the user to make or approve this change."
    )


def reason(path: str, info: dict[str, object], matcher: ModuleType) -> str:
    if matcher.is_protected(path, info["always_human"]):
        return REASONS["always"]
    if not matcher.is_protected(path, info["declared"]):
        return REASONS["undeclared"]
    detail = info.get("reason")
    if isinstance(detail, str) and detail:
        return detail
    if info["approval"] == "stale":
        return REASONS["stale"]
    return REASONS["missing"]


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


def approval_info(tree: Path) -> dict[str, object]:
    branch = subprocess.run(
        ["git", "-C", str(tree), "branch", "--show-current"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    if BRANCH.fullmatch(branch) is None:
        return {"allowed": [], "declared": [], "always_human": [], "approval": "missing"}
    result = subprocess.run(
        ["orchestra", "declared-paths", "--branch", branch, "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"orchestra declared-paths exited {result.returncode}: {result.stderr.strip()}"
        )
    info = json.loads(result.stdout)
    if not isinstance(info, dict):
        raise TypeError("orchestra JSON is not an object")
    for key in ("allowed", "declared", "always_human"):
        value = info.get(key)
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise TypeError(f"{key} is not a list of strings")
    if info.get("approval") not in ("current", "missing", "stale"):
        raise TypeError("approval is not current, missing or stale")
    return info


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
        elif isinstance(command, str) and QUARANTINE.search(command):
            deny("Only the user may quarantine a level. Ask the user to run this command.")
        return
    if payload.get("tool_name") in FILE_TOOLS and not hook_installed():
        deny(
            "The gate-file pre-commit hook is not installed. "
            "Ask the user to run once: git config core.hooksPath .githooks, then retry."
        )
        return
    target = target_path(payload)
    if target is None:
        return
    tree = checkout(target)
    rel = relative(target, tree)
    if rel in ALWAYS_HUMAN:
        deny(refusal(target, REASONS["always"]))
        return
    matcher = load_matcher()
    if not matcher.is_protected(rel, matcher.load_patterns(LIST_FILE.read_text())):
        return
    try:
        info = approval_info(tree)
    except Exception as error:
        deny(f"gate_file_guard failed closed: {type(error).__name__}: {error}. {refusal(target)}")
        return
    if not matcher.is_protected(rel, info["allowed"]):
        deny(refusal(target, reason(rel, info, matcher)))


def main() -> int:
    try:
        check()
    except Exception as error:
        deny(f"gate_file_guard failed closed: {type(error).__name__}: {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
