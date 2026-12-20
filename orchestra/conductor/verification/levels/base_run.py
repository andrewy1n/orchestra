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


def _messages(
    messages: Mapping[str, str], cwd: Path, pytest_root: Path, paths: Sequence[Path]
) -> dict[tuple[Path, str], str]:
    found: dict[tuple[Path, str], str] = {}
    for node, message in messages.items():
        text = message
        for path in paths:
            text = text.replace(str(path), "<root>")
        found[_node_path(node, cwd, pytest_root)] = text
    return found


def _same_reason(
    base: Mapping[tuple[Path, str], str],
    head: Mapping[tuple[Path, str], str],
    targets: Mapping[tuple[Path, str], str],
    merge_base: str,
) -> Attribution:
    for target, node in targets.items():
        at_base, at_head = base.get(target), head.get(target)
        if at_base is None or at_head is None:
            return Attribution(
                reason=f"cannot compare why {node} fails at the merge base {merge_base[:12]}: "
                "the output gives no failure message"
            )
        if at_base != at_head:
            return Attribution(
                reason=f"{node} fails at the merge base {merge_base[:12]} for another reason: "
                f"base: {at_base[:300]}; head: {at_head[:300]}"
            )
    return Attribution(owner="outside-the-diff", replay_revision=merge_base)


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
    head_messages: Mapping[str, str] | None = None,
    node_cwd: Path | None = None,
) -> Attribution:
    """Give a failure the owner `outside-the-diff` only when it fails the same way at the base."""
    if not node_ids:
        return Attribution(reason="the output names no failing test, so no base run")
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
                targets: dict[tuple[Path, str], str] = {}
                heads: dict[tuple[Path, str], tuple[Path, str]] = {}
                ids: list[str] = []
                for node in node_ids:
                    path, suffix = _node_path(node, node_cwd or cwd, pytest_root)
                    if not path.is_relative_to(root.resolve()):
                        return Attribution(
                            reason=f"failing test {node} resolves to {path}, "
                            f"outside the repository {root}"
                        )
                    file = tree / path.relative_to(root.resolve())
                    if not file.resolve().is_relative_to(tree.resolve()):
                        return Attribution(
                            reason=f"failing test {node} leaves the merge-base checkout"
                        )
                    if not file.is_file():
                        return Attribution(
                            reason=f"failing test {node} is not in the merge base "
                            f"{merge_base[:12]}, so the change added it"
                        )
                    target = (file, suffix)
                    if target not in targets:
                        targets[target] = node
                        heads[target] = (path, suffix)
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
                at_base = _messages(
                    pytest_output.failure_messages(output),
                    base_cwd,
                    replay_root,
                    (tree, root.resolve()),
                )
                by_path = _messages(
                    head_messages or {}, node_cwd or cwd, pytest_root, (root.resolve(),)
                )
                at_head = {
                    target: by_path[head] for target, head in heads.items() if head in by_path
                }
            finally:
                if (tree / ".git").is_file():
                    git.text("worktree", "remove", "--force", str(tree))
    except RunTimeout:
        return Attribution(reason=f"base run timed out after {timeout}s")
    except (OSError, ToolError, ValueError) as error:
        return Attribution(reason=f"base run failed: {error}")
    if result.returncode == 0:
        return Attribution(
            reason=f"all {len(targets)} failing tests pass at the merge base {merge_base[:12]}"
        )
    if result.returncode != 1:
        detail = (result.stderr.strip() or result.stdout.strip())[-1000:]
        return Attribution(reason=f"base run exited with code {result.returncode}: {detail}")
    if not failed:
        detail = (result.stderr.strip() or result.stdout.strip())[-1000:]
        return Attribution(
            reason=f"base run exited with code 1 and named no failing test: {detail}"
        )
    if passing := [node for target, node in targets.items() if target not in failed]:
        return Attribution(
            reason=f"{len(passing)} of {len(targets)} failing tests pass at the merge base "
            f"{merge_base[:12]}: {', '.join(passing[:10])}"
        )
    return _same_reason(at_base, at_head, targets, merge_base)
