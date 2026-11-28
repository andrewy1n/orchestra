"""Find phase-diff files that match the protected-path list."""

from __future__ import annotations

import re
from pathlib import Path

from orchestra.conductor.verification.review.path_match import is_protected, load_patterns
from orchestra.tools import Git

PROTECTED_PATHS_FILE = ".claude/gate-protected-paths.txt"


def _patterns(work: Path, phase_head: str) -> list[str]:
    raw = Git(work).show_bytes(phase_head, PROTECTED_PATHS_FILE)
    return [] if raw is None else load_patterns(raw.decode())


def changed_protected_paths(work: Path, *, phase_head: str, phase_diff: str) -> list[str]:
    patterns = _patterns(work, phase_head)
    if not patterns:
        return []
    changed = [
        match.group(1)
        for match in re.finditer(r"^diff --git a/.+? b/(.+)$", phase_diff, re.MULTILINE)
    ]
    return [path for path in changed if is_protected(path, patterns)]


def protected_paths_section(paths: list[str]) -> str:
    lines = [
        "## Protected paths changed",
        "",
        "This phase diff changes protected paths. Report one `judgment` finding per path "
        "below. The parent writes `needs: human` for each.",
        "",
    ]
    lines += [f"- {path}" for path in paths]
    return "\n".join(lines) + "\n"
