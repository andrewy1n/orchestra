"""Add a worktree for the loop and run the project's setup command in it."""

from __future__ import annotations

from pathlib import Path

from orchestra.canon.project_config import load_project_config
from orchestra.tools import Git
from orchestra.tools.cli_tool import CliTool, RunTimeout

SETUP_TIMEOUT_SECONDS = 1800
_OUTPUT_LIMIT = 4000


class WorktreeSetupError(RuntimeError):
    """The setup command of a new worktree failed; the worktree was removed."""


def add_worktree(repo: Path, tree: Path, branch: str) -> None:
    """Add `tree` on `branch`, then run `[deliver] worktree_setup` in it once."""
    git = Git(repo)
    git.add_worktree(tree, branch)
    command = load_project_config(tree).deliver.worktree_setup
    if command is None:
        return
    try:
        done = CliTool(tree, timeout=SETUP_TIMEOUT_SECONDS).capture_group(["sh", "-c", command])
    except RunTimeout:
        _remove(git, tree)
        raise WorktreeSetupError(
            f"worktree setup `{command}` timed out after {SETUP_TIMEOUT_SECONDS}s in {tree}"
        ) from None
    if done.returncode != 0:
        _remove(git, tree)
        output = "\n".join(part.strip() for part in (done.stdout, done.stderr) if part.strip())
        raise WorktreeSetupError(
            f"worktree setup `{command}` exited {done.returncode} in {tree}\n"
            f"{output[-_OUTPUT_LIMIT:]}"
        )


def _remove(git: Git, tree: Path) -> None:
    git.text("worktree", "remove", "--force", str(tree))
