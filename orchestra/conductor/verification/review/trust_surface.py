"""Audit `base..head` edits against `[verification.trust_surface].paths` from `base`."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from orchestra.canon.project_config import (
    CONFIG_PATH,
    DEFAULT_TRUST_SURFACE_PATHS,
    load_project_config_at_revision,
)
from orchestra.conductor.verification.review.path_match import is_protected
from orchestra.tools import Git


def _effective_base(git: Git, base: str, phase_head: str) -> str:
    result = git.run("merge-base", phase_head, base)
    if result.returncode == 0:
        fork = result.stdout.strip()
        if fork:
            return fork
    return base


def trust_surface_patterns(work: Path, base: str) -> tuple[str, ...]:
    """Load `[verification.trust_surface].paths` from `base`, always including `orchestra.toml`."""
    git = Git(work)
    commit = git.resolve(base)
    if commit is None:
        return DEFAULT_TRUST_SURFACE_PATHS
    if git.show_bytes(commit, CONFIG_PATH) is None:
        return DEFAULT_TRUST_SURFACE_PATHS
    return load_project_config_at_revision(work, commit).trust_surface_paths


def changed_trust_surface_paths(work: Path, *, base: str, phase_head: str = "HEAD") -> list[str]:
    """Return sorted repo-relative paths changed in `base..phase_head` matching `base`'s trust surface."""
    git = Git(work)
    effective_base = _effective_base(git, base, phase_head)
    result = git.run("diff", "--name-only", "--no-renames", "-z", f"{effective_base}..{phase_head}")
    if result.returncode != 0:
        raise RuntimeError(
            f"cannot list changed paths {effective_base}..{phase_head}: {result.stderr.strip()}"
        )
    patterns = list(trust_surface_patterns(work, effective_base))
    changed = sorted({line for line in result.stdout.split("\0") if line})
    return [path for path in changed if is_protected(path, patterns)]


def trust_surface_section(paths: Sequence[str]) -> str:
    """Render the `## Trust-surface edits` section for the reviewer brief."""
    lines = [
        "## Trust-surface edits",
        "",
        "The phase modifies the following trust-surface paths (matched against "
        "`[verification.trust_surface].paths` from `base`):",
        "",
        *(f"- {path}" for path in paths),
        "",
        "Audit these changes closely against the contract and standing constraints. "
        "Do **not** emit a `judgment` blocker merely because a file was touched; "
        "block only when the change weakens guarantees or violates an agreed "
        "requirement without contract justification.",
    ]
    return "\n".join(lines)
