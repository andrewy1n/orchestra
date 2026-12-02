"""Find phase-diff files that match the protected-path list."""

from __future__ import annotations

import re
from pathlib import Path

from orchestra.conductor.verification.review.path_match import is_protected, load_patterns
from orchestra.tools import Git

PROTECTED_PATHS_FILE = ".claude/gate-protected-paths.txt"
GUARD_OWNED_PATHS = frozenset(
    {
        PROTECTED_PATHS_FILE,
        ".claude/hooks/gate_file_guard.py",
        ".claude/settings.json",
        "orchestra/conductor/verification/review/path_match.py",
        ".githooks/pre-commit",
    }
)
ALWAYS_HUMAN_PATHS = frozenset(
    {PROTECTED_PATHS_FILE, ".claude/hooks/gate_file_guard.py", ".claude/settings.json"}
)
_WILDCARDS = "*?"


def _patterns(work: Path, base: str) -> list[str]:
    raw = Git(work).show_bytes(base, PROTECTED_PATHS_FILE)
    return [] if raw is None else load_patterns(raw.decode())


def changed_protected_paths(work: Path, *, base: str, phase_head: str) -> list[str]:
    result = Git(work).run("diff", "--name-only", "--no-renames", "-z", f"{base}..{phase_head}")
    if result.returncode != 0:
        raise RuntimeError(
            f"cannot list changed paths {base}..{phase_head}: {result.stderr.strip()}"
        )
    patterns = _patterns(work, base)
    if not patterns:
        return []
    changed = [line for line in result.stdout.split("\0") if line]
    return [
        path for path in changed if path == PROTECTED_PATHS_FILE or is_protected(path, patterns)
    ]


def declared_paths(phase_body: str) -> list[str]:
    match = re.search(r"^## Protected paths[ \t]*\n(.*?)(?=^## |\Z)", phase_body, re.M | re.S)
    return [] if match is None else load_patterns(match.group(1))


def is_broad(declaration: str) -> bool:
    segments = declaration.split("/")
    if any(char in segments[0] for char in _WILDCARDS):
        return True
    if len(segments) == 1:
        return False
    if len(segments) == 2:
        return segments[1] in {"*", "**"}
    return "**" in segments[:-1] or any(char in segments[1] for char in _WILDCARDS)


def effective_declared_paths(phase_body: str) -> list[str]:
    return [item for item in declared_paths(phase_body) if not is_broad(item)]


def allowed_paths(declared: list[str]) -> list[str]:
    return [item for item in declared if item not in ALWAYS_HUMAN_PATHS]


def protected_paths_section(paths: list[str], declared: list[str], approval: str) -> str:
    ignored = [item for item in declared if is_broad(item)]
    narrow = [item for item in declared if not is_broad(item)]
    current = approval == "current"
    expected = [
        path
        for path in paths
        if is_protected(path, narrow)
        and (path not in ALWAYS_HUMAN_PATHS and (current or path not in GUARD_OWNED_PATHS))
    ]
    undeclared = [path for path in paths if path not in expected]
    lines = ["## Protected paths changed", "", "### Expected (declared)", ""]
    lines += [f"- {path}" for path in expected] or ["(none)"]
    lines += ["", "The phase body declares these paths. Report no finding for them.", ""]
    lines += ["### Needs human (undeclared)", ""]
    lines += [f"- {path}" for path in undeclared] or ["(none)"]
    if undeclared:
        lines += [
            "",
            "Report one `judgment` finding per undeclared path above. The parent writes "
            "`needs: human` for each.",
        ]
    if ignored:
        lines += ["", "### Ignored declarations", ""]
        lines += [f"- `{item}`" for item in ignored]
        lines += ["", "These declarations are too broad. They cover no path."]
    return "\n".join(lines) + "\n"
