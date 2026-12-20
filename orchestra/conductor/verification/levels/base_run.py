"""Replay named pytest failures at the merge base."""

from __future__ import annotations

import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path

from orchestra.conductor.verification.check import parse_failing_node_ids
from orchestra.tools import CliTool, Git, RunTimeout
from orchestra.tools.errors import ToolError
from orchestra.tuner.evidence.levels import FailureOwner


def classify(
    root: Path,
    cwd: Path,
    base: str | None,
    revision: str,
    node_ids: Sequence[str],
    env: Mapping[str, str],
    timeout: int,
) -> tuple[FailureOwner, str]:
    if not node_ids:
        return "code", ""
    if not base:
        return "code", "base run could not start: no base revision"
    git = Git(root)
    child_env = {
        key: value
        for key, value in env.items()
        if key not in {"VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT"}
    }
    try:
        relative_cwd = cwd.resolve().relative_to(root.resolve())
        merge_base = git.merge_base(base, revision)
        with tempfile.TemporaryDirectory(prefix="orchestra-base-run-") as scratch:
            tree = Path(scratch) / "checkout"
            try:
                git.add_detached_worktree(tree, merge_base)
                base_cwd = tree / relative_cwd
                for node in node_ids:
                    file = (base_cwd / node.split("::", 1)[0]).resolve()
                    if not file.is_relative_to(tree.resolve()) or not file.is_file():
                        return "code", ""
                ids = list(dict.fromkeys(node_ids))
                result = CliTool(base_cwd, timeout=timeout, env=child_env).capture_group(
                    ["uv", "run", "--frozen", "pytest", *ids]
                )
            finally:
                if (tree / ".git").is_file():
                    git.text("worktree", "remove", "--force", str(tree))
    except RunTimeout:
        return "code", f"base run timed out after {timeout}s"
    except (OSError, ToolError, ValueError) as error:
        return "code", f"base run failed: {error}"
    if result.returncode == 1:
        failed = set(parse_failing_node_ids(f"{result.stdout}\n{result.stderr}"))
        if failed.issuperset(ids):
            return "outside-the-diff", ""
        if not failed and result.stderr.strip():
            return "code", f"base run exited with code 1: {result.stderr.strip()[-1000:]}"
    elif result.returncode != 0:
        detail = (result.stderr.strip() or result.stdout.strip())[-1000:]
        return "code", f"base run exited with code {result.returncode}: {detail}"
    return "code", ""
