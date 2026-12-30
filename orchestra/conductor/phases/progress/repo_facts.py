"""Read the repository facts that the version 2 blueprint rules check paths against."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from orchestra.canon.types import Record
from orchestra.config.project_config import load_project_config
from orchestra.score.planning.contract_rules import RepoFacts
from orchestra.score.planning.phase import current_phase_model, landing_base_ref
from orchestra.tools.errors import ToolError
from orchestra.tools.git import Git
from orchestra.tuner.selection.settings import pytest_batches


def _batch_directories(root: Path) -> tuple[str, ...]:
    targets: list[str] = []
    for batch in pytest_batches(load_project_config(root)):
        previous = ""
        for arg in batch:
            if not arg.startswith("-") and previous != "--ignore":
                target = arg.rstrip("/").removeprefix("./")
                if target:
                    targets.append(target)
            previous = arg
    return tuple(targets)


def _tree_paths(listing: str) -> tuple[frozenset[str], frozenset[str]]:
    files: set[str] = set()
    directories: set[str] = set()
    for entry in listing.split("\0"):
        metadata, tab, path = entry.partition("\t")
        if not tab:
            continue
        if metadata.split()[1] == "tree":
            directories.add(f"{path}/")
        else:
            files.add(path)
    return frozenset(files), frozenset(directories)


def build_repo_facts(
    records: Sequence[Record], phase: str, root: Path, *, base_revision: str | None = None
) -> RepoFacts | str:
    """The facts at the merge base of HEAD and the Landing base, or one problem that names the cause."""
    model = current_phase_model(phase, records)
    base = landing_base_ref(model)
    try:
        top = Git(root).root()
        git = Git(top)
        merge_base = git.merge_base("HEAD", base_revision or base)
        files, directories = _tree_paths(git.ls_tree(merge_base, include_trees=True))
    except (ToolError, ValueError) as exc:
        return f"blueprint: cannot read repository facts at base {base!r}: {exc}"
    try:
        batches = _batch_directories(top)
    except ValueError as exc:
        problem = f"blueprint: cannot read {top / 'orchestra.toml'}: {exc}"
        return RepoFacts(base, merge_base, files, directories, None, problem)
    return RepoFacts(base, merge_base, files, directories, batches)
