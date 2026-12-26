"""Git repository context checks for the git-filesystem backend."""

from __future__ import annotations

from pathlib import Path

from orchestra.tools.cli_tool import RunFn, run_subprocess
from orchestra.tools.errors import OrchestraError, ToolError, ToolNotFoundError
from orchestra.tools.git import Git


class GitContextError(OrchestraError):
    pass


def assert_git_context(start: Path, *, run: RunFn = run_subprocess) -> Path:
    try:
        return Git(start, run=run).root()
    except ToolNotFoundError as exc:
        raise GitContextError("git executable not found") from exc
    except ToolError as exc:
        raise GitContextError(exc.stderr.strip() or str(exc)) from exc
