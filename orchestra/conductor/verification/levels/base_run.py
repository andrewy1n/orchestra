"""Replay named pytest failures at the merge base."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from orchestra.tools import CliTool, Git, RunTimeout, pytest_output
from orchestra.tools.errors import ToolError
from orchestra.tuner.evidence.levels import FailureOwner


@dataclass(frozen=True)
class Attribution:
    owner: FailureOwner = "code"
    reason: str = ""
    replay_revision: str | None = None


def _node_path(node: str, cwd: Path, pytest_root: Path) -> tuple[Path, str]:
    path, separator, name = node.partition("::")
    local = cwd.resolve() / path
    reported = local if local.is_file() else pytest_root.resolve() / path
    return Path(os.path.abspath(reported)), separator + name


def classify(
    root: Path,
    cwd: Path,
    pytest_root: Path,
    base: str | None,
    revision: str,
    node_ids: Sequence[str],
    env: Mapping[str, str],
    timeout: int,
    *,
    node_cwd: Path | None = None,
) -> Attribution:
    if not node_ids:
        return Attribution()
    if not base:
        return Attribution(reason="base run could not start: no base revision")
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
            tree = Path(scratch).resolve() / "checkout"
            try:
                git.add_detached_worktree(tree, merge_base)
                base_cwd = tree / relative_cwd
                targets: set[tuple[Path, str]] = set()
                ids: list[str] = []
                for node in node_ids:
                    path, suffix = _node_path(node, node_cwd or cwd, pytest_root)
                    if not path.is_relative_to(root.resolve()):
                        return Attribution()
                    file = tree / path.relative_to(root.resolve())
                    if not file.resolve().is_relative_to(tree.resolve()) or not file.is_file():
                        return Attribution()
                    target = (file, suffix)
                    if target not in targets:
                        targets.add(target)
                        ids.append(os.path.relpath(file, base_cwd) + suffix)
                result = CliTool(base_cwd, timeout=timeout, env=child_env).capture_group(
                    ["uv", "run", "--frozen", "pytest", *ids]
                )
                output = f"{result.stdout}\n{result.stderr}"
                replay_root = pytest_output.pytest_rootdir(output, tree)
                failed = {
                    _node_path(node, base_cwd, replay_root)
                    for node in pytest_output.parse_failing_node_ids(output)
                }
            finally:
                if (tree / ".git").is_file():
                    git.text("worktree", "remove", "--force", str(tree))
    except RunTimeout:
        return Attribution(reason=f"base run timed out after {timeout}s")
    except (OSError, ToolError, ValueError) as error:
        return Attribution(reason=f"base run failed: {error}")
    if result.returncode == 1:
        if failed.issuperset(targets):
            return Attribution(owner="outside-the-diff", replay_revision=merge_base)
        if not failed and result.stderr.strip():
            return Attribution(
                reason=f"base run exited with code 1: {result.stderr.strip()[-1000:]}"
            )
    elif result.returncode != 0:
        detail = (result.stderr.strip() or result.stdout.strip())[-1000:]
        return Attribution(reason=f"base run exited with code {result.returncode}: {detail}")
    return Attribution()
