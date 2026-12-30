"""Add a worktree for the loop and run the project's setup command in it."""

from __future__ import annotations

from pathlib import Path

from orchestra.config.project_config import ProjectConfigError, load_project_config
from orchestra.tools import Git
from orchestra.tools.cli_tool import CliTool, RunTimeout
from orchestra.tools.errors import OrchestraError, ToolError

SETUP_TIMEOUT_SECONDS = 1800
_OUTPUT_LIMIT = 4000


class WorktreeSetupError(OrchestraError, RuntimeError):
    """The setup command of a new worktree could not run or failed."""


def add_worktree(repo: Path, tree: Path, branch: str) -> None:
    """Add `tree` on `branch`, then run the repository's `[deliver] worktree_setup` in it once.

    The command comes from `repo`, so a branch cut before the setting existed still gets it.
    """
    try:
        command = load_project_config(repo).deliver.worktree_setup
    except ProjectConfigError as error:
        raise WorktreeSetupError(f"cannot read worktree setup from {repo}: {error}") from error
    git = Git(repo)
    git.add_worktree(tree, branch)
    if command is None:
        return
    try:
        done = CliTool(tree, timeout=SETUP_TIMEOUT_SECONDS).capture_group(["sh", "-c", command])
    except RunTimeout:
        problem = f"worktree setup `{command}` timed out after {SETUP_TIMEOUT_SECONDS}s in {tree}"
        _remove_after(git, tree, problem)
        raise WorktreeSetupError(problem) from None
    if done.returncode != 0:
        output = "\n".join(part.strip() for part in (done.stdout, done.stderr) if part.strip())
        problem = (
            f"worktree setup `{command}` exited {done.returncode} in {tree}\n"
            f"{output[-_OUTPUT_LIMIT:]}"
        )
        _remove_after(git, tree, problem)
        raise WorktreeSetupError(problem)


def _remove_after(git: Git, tree: Path, problem: str) -> None:
    """Remove the failed worktree, keeping the setup problem when removal fails too."""
    try:
        git.text("worktree", "remove", "--force", str(tree))
    except ToolError as error:
        raise WorktreeSetupError(
            f"{problem}\nremoving {tree} also failed: {error}; remove it before the next run"
        ) from error
