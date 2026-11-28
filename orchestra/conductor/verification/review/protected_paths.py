"""Find phase-diff files that match the protected-path list."""

from __future__ import annotations

import re
from pathlib import Path

from orchestra.tools import Git

PROTECTED_PATHS_FILE = ".claude/gate-protected-paths.txt"


def _glob_regex(glob: str) -> re.Pattern[str]:
    parts: list[str] = []
    index = 0
    while index < len(glob):
        if glob.startswith("**/", index):
            parts.append("(?:.*/)?")
            index += 3
        elif glob.startswith("**", index):
            parts.append(".*")
            index += 2
        elif glob[index] == "*":
            parts.append("[^/]*")
            index += 1
        elif glob[index] == "?":
            parts.append("[^/]")
            index += 1
        else:
            parts.append(re.escape(glob[index]))
            index += 1
    return re.compile("".join(parts))


def _patterns(work: Path, phase_head: str) -> list[re.Pattern[str]]:
    raw = Git(work).show_bytes(phase_head, PROTECTED_PATHS_FILE)
    if raw is None:
        return []
    globs = (line.strip() for line in raw.decode().splitlines())
    return [_glob_regex(glob) for glob in globs if glob and not glob.startswith("#")]


def changed_protected_paths(work: Path, *, base: str, phase_head: str) -> list[str]:
    patterns = _patterns(work, phase_head)
    result = Git(work).run("diff", "--name-only", "--no-renames", f"{base}..{phase_head}")
    if result.returncode != 0:
        raise RuntimeError(
            f"cannot list changed files {base}..{phase_head}: {result.stderr.strip()}"
        )
    changed = [line for line in result.stdout.splitlines() if line]
    return [path for path in changed if any(p.fullmatch(path) for p in patterns)]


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
