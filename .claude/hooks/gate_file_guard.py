from __future__ import annotations

import fnmatch
import importlib.util
import itertools
import json
import os
import re
import shlex
import sys
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parents[2]
LIST_FILE = ROOT / ".claude" / "gate-protected-paths.txt"
MATCHER_FILE = ROOT / "orchestra" / "conductor" / "verification" / "review" / "path_match.py"
FILE_TOOLS = frozenset({"Edit", "Write", "MultiEdit", "NotebookEdit"})
OPERATORS = frozenset({"|", "|&", "||", "&", "&&", ";", ";;", "(", ")"})
KEYWORDS = frozenset({"then", "do", "else", "elif", "if", "while", "until", "!", "{"})
PUNCTUATION = frozenset("<>&|;()")
READ_ONLY = frozenset(
    {"cat", "grep", "egrep", "fgrep", "rg", "ls", "head", "tail", "wc", "diff", "stat", "file"}
)
TOOLS = frozenset({"orchestra", "canon", "pytest", "basedpyright"})
GIT_READ = frozenset({"diff", "log", "show", "status", "blame", "ls-files", "add", "commit"})
RUFF_WRITE = frozenset({"--fix", "--unsafe-fixes", "--fix-only"})
FIND_WRITE = frozenset(
    {"-exec", "-execdir", "-ok", "-okdir", "-delete", "-fprint", "-fprint0", "-fprintf", "-fls"}
)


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
    lexer.whitespace = " \t\r"
    lexer.commenters = ""
    return list(lexer)


def segments(words: list[str]) -> list[list[str]]:
    result: list[list[str]] = [[]]
    for word in words:
        if word in OPERATORS:
            result.append([])
            continue
        for index, part in enumerate(word.split("\n")):
            if index:
                result.append([])
            if part:
                result[-1].append(part)
    for segment in result:
        while segment and segment[0] in KEYWORDS:
            segment.pop(0)
    return result


def read_only(segment: list[str]) -> bool:
    if not segment:
        return True
    command, args = Path(segment[0]).name, segment[1:]
    if command in READ_ONLY or command in TOOLS:
        return True
    if command == "uv" and args[:1] == ["run"]:
        rest = list(itertools.dropwhile(lambda a: a.startswith("-"), args[1:]))
        return read_only(rest)
    if command == "uvx" and args:
        return read_only([args[0].split("@")[0], *args[1:]])
    if command in {"python", "python3"}:
        return args[:2] == ["-m", "pytest"]
    if command == "ruff":
        if args[:1] == ["check"]:
            return RUFF_WRITE.isdisjoint(args)
        return args[:1] == ["format"] and ("--check" in args or "--diff" in args)
    if command == "sed":
        in_place = any(a.startswith("--in-place") or re.fullmatch(r"-[^-]*i.*", a) for a in args)
        return "-n" in args and not in_place
    if command == "find":
        return FIND_WRITE.isdisjoint(args)
    if command == "git":
        return (
            bool(args) and args[0] in GIT_READ and not any(a.startswith("--output") for a in args)
        )
    return False


def is_redirect(word: str) -> bool:
    return ">" in word and set(word) <= PUNCTUATION


def candidates(word: str) -> list[str]:
    return [word, *filter(None, re.split(r"[\s;&|()<>'\"=,]+", word))]


def names_protected(word: str, cwd: Path, globs: list[str], matcher: ModuleType) -> bool:
    rel = relative(word, cwd)
    if matcher.is_protected(rel, globs) or holds_protected(rel, globs):
        return True
    return any(c in rel for c in "*?[") and any(fnmatch.fnmatchcase(g, rel) for g in globs)


def refused_bash_paths(command: str, cwd: Path, globs: list[str], matcher: ModuleType) -> list[str]:
    refused: list[str] = []
    for segment in segments(tokens(command)):
        if segment[:1] == ["cd"]:
            cwd = Path(os.path.normpath(cwd / (segment[1] if len(segment) > 1 else Path.home())))
            continue
        if read_only(segment):
            checked = [w for prev, w in itertools.pairwise(segment) if is_redirect(prev)]
        else:
            checked = segment
        refused += [
            c
            for word in checked
            for c in candidates(word)
            if names_protected(c, cwd, globs, matcher)
        ]
    return refused


def refused_paths(payload: dict[str, object], globs: list[str], matcher: ModuleType) -> list[str]:
    tool = payload.get("tool_name")
    tool_input = payload.get("tool_input")
    if not isinstance(tool_input, dict):
        return []
    if tool in FILE_TOOLS:
        path = tool_input.get("notebook_path" if tool == "NotebookEdit" else "file_path")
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
