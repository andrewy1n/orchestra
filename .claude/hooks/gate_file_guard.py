from __future__ import annotations

import importlib.util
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
REDIRECTS = frozenset({">", ">>", "&>", "&>>", ">|"})
OPERATORS = frozenset({"|", "||", "&", "&&", ";", ";;", "(", ")"})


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


def holds_protected(rel: str, globs: list[str]) -> bool:
    return rel == "." or any(glob.startswith(f"{rel}/") for glob in globs)


def tokens(command: str) -> list[str]:
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    return list(lexer)


def segments(words: list[str]) -> list[list[str]]:
    result: list[list[str]] = [[]]
    for word in words:
        if word in OPERATORS:
            result.append([])
        else:
            result[-1].append(word)
    return result


def split_redirects(segment: list[str]) -> tuple[list[str], list[str]]:
    targets: list[str] = []
    words: list[str] = []
    redirected = False
    for word in segment:
        if word in REDIRECTS:
            redirected = True
        elif redirected:
            targets.append(word)
            redirected = False
        else:
            words.append(word)
    return words, targets


def segment_targets(segment: list[str]) -> tuple[list[str], list[str]]:
    words, targets = split_redirects(segment)
    trees: list[str] = []
    while words and "=" in words[0] and not words[0].startswith("-"):
        words = words[1:]
    if not words:
        return targets, trees
    command, args = Path(words[0]).name, words[1:]
    operands = [a for a in args if not a.startswith("-")]
    if command == "tee":
        targets += operands
    elif command == "rm" or command == "mv":
        trees += operands
    elif command == "cp" and len(operands) >= 2:
        trees.append(operands[-1])
    elif command == "git" and operands:
        sub, rest = operands[0], operands[1:]
        if sub in {"rm", "restore"}:
            trees += rest
        elif sub == "checkout" and "--" in args:
            trees += args[args.index("--") + 1 :]
    elif command == "sed" and any(
        a == "--in-place" or a.startswith(("-i", "--in-place=")) for a in args
    ):
        targets += operands[1:]
    return targets, trees


def refused_bash_paths(command: str, cwd: Path, globs: list[str], matcher: ModuleType) -> list[str]:
    refused: list[str] = []
    for segment in segments(tokens(command)):
        words, _ = split_redirects(segment)
        if words[:1] == ["cd"]:
            cwd = Path(os.path.normpath(cwd / (words[1] if len(words) > 1 else Path.home())))
            continue
        targets, trees = segment_targets(segment)
        refused += [t for t in targets if matcher.is_protected(relative(t, cwd), globs)]
        for tree in trees:
            rel = relative(tree, cwd)
            if matcher.is_protected(rel, globs) or holds_protected(rel, globs):
                refused.append(tree)
    return refused


def refused_paths(payload: dict[str, object], globs: list[str], matcher: ModuleType) -> list[str]:
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return []
    if tool in FILE_TOOLS:
        path = tool_input.get("file_path")
        if not isinstance(path, str):
            return []
        return [path] if matcher.is_protected(relative(path, ROOT), globs) else []
    if tool == "Bash":
        command = tool_input.get("command")
        cwd = payload.get("cwd")
        if not isinstance(cwd, str) or not cwd:
            raise ValueError("Bash payload has no cwd")
        if not isinstance(command, str):
            return []
        return refused_bash_paths(command, Path(cwd), globs, matcher)
    return []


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
