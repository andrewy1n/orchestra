"""Find phase-diff files that match the protected-path list."""

from __future__ import annotations

import re
from pathlib import Path

from orchestra.conductor.verification.review.path_match import is_protected, load_patterns
from orchestra.tools import Git

PROTECTED_PATHS_FILE = ".claude/gate-protected-paths.txt"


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


def protected_paths_section(paths: list[str], declared: list[str]) -> str:
    expected = [path for path in paths if is_protected(path, declared)]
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
    return "\n".join(lines) + "\n"
