from __future__ import annotations

import importlib.util
import itertools
import json
import os
import shlex
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
LIST_FILE = ROOT / ".claude" / "gate-protected-paths.txt"
MATCHER_FILE = ROOT / "orchestra" / "conductor" / "verification" / "review" / "path_match.py"
FILE_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
REDIRECTS = frozenset({">", ">>"})
OPERATORS = frozenset({"|", "||", "&", "&&", ";", ";;", "(", ")"})


def load_matcher() -> ModuleType:
    spec = importlib.util.spec_from_file_location("path_match", MATCHER_FILE)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MATCHER = load_matcher()


def patterns() -> list[str]:
    return MATCHER.load_patterns(LIST_FILE.read_text())


def relative(path: str) -> str:
    resolved = Path(os.path.normpath(Path.cwd() / path))
    try:
        return resolved.relative_to(ROOT).as_posix()
    except ValueError:
        return path


def is_protected(path: str, globs: list[str]) -> bool:
    rel = relative(path)
    return MATCHER.is_protected(rel, globs)


def tokens(command: str) -> list[str]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        return list(lexer)
    except ValueError:
        return command.split()


def segments(words: list[str]) -> list[list[str]]:
    result: list[list[str]] = [[]]
    for word in words:
        if word in OPERATORS:
            result.append([])
        else:
            result[-1].append(word)
    return result


def segment_targets(segment: list[str]) -> list[str]:
    targets = [after for before, after in itertools.pairwise(segment) if before in REDIRECTS]
    words = [w for w in segment if w not in REDIRECTS]
    while words and "=" in words[0] and not words[0].startswith("-"):
        words = words[1:]
    if not words:
        return targets
    command, args = Path(words[0]).name, words[1:]
    operands = [a for a in args if not a.startswith("-")]
    if command == "tee":
        targets += operands
    elif command in {"cp", "mv"} and len(operands) >= 2:
        targets.append(operands[-1])
    elif command == "sed" and any(
        a == "--in-place" or a.startswith(("-i", "--in-place=")) for a in args
    ):
        targets += operands[1:]
    return targets


def bash_targets(command: str) -> list[str]:
    return [t for segment in segments(tokens(command)) for t in segment_targets(segment)]


def written_paths(payload: dict[str, object]) -> list[str]:
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return []
    if tool in FILE_TOOLS:
        path = tool_input.get("file_path")
        return [path] if isinstance(path, str) else []
    if tool == "Bash":
        command = tool_input.get("command")
        return bash_targets(command) if isinstance(command, str) else []
    return []


def main() -> int:
    try:
        payload = json.loads(sys.stdin.read())
    except json.JSONDecodeError:
        return 0
    if not isinstance(payload, dict):
        return 0
    globs = patterns()
    for path in written_paths(payload):
        if is_protected(path, globs):
            reason = (
                f"{path} is a protected gate file. Do not write it. "
                "Ask the user to make or approve this change."
            )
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
            return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
