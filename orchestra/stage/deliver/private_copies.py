"""Give each parallel job a private clone, so that no job owns a real worktree."""

from __future__ import annotations

import re
import shutil
import tempfile
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TypeVar

from orchestra.conductor.agents import AgentResult
from orchestra.stage.deliver import prompts
from orchestra.stage.deliver.guard import Snapshot, change_since, snapshot
from orchestra.tools.git import Git

_Result = TypeVar("_Result", bound=AgentResult)


@dataclass(frozen=True)
class PrivateCopy:
    root: Path
    path: Path
    start: Snapshot


def make_copy(repo: Path, root: Path, base: str) -> PrivateCopy:
    """Clone the branch of a worktree, with its uncommitted work."""
    # The global store is found by directory name, so the clone keeps the repository's.
    path = Path(tempfile.mkdtemp(prefix="orchestra-job-")).resolve() / repo.name
    branch = Git(root).current_branch()
    Git(repo).text("clone", "--quiet", "--no-tags", "--branch", branch, str(repo), str(path))
    clone = Git(path)
    clone.text("remote", "remove", "origin")
    if branch != base and (revision := Git(repo).resolve(base)):
        clone.create_branch(base, revision)
    _mirror(root, path, snapshot(root).files)
    return PrivateCopy(root, path, snapshot(path))


def bring_back(copies: Iterable[PrivateCopy]) -> None:
    for copy in copies:
        _mirror(copy.path, copy.root, change_since(copy.path, copy.start).paths)
        shutil.rmtree(copy.path.parent)


def _mirror(source: Path, target: Path, paths: Iterable[str]) -> None:
    names = tuple(paths)
    for name in names:
        old = target / name
        if old.is_symlink() or old.is_file():
            old.unlink()
    for name in names:
        new, old = source / name, target / name
        if new.is_symlink() or new.is_file():
            if old.is_dir():
                shutil.rmtree(old)
            old.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(new, old, follow_symlinks=False)
        elif new.is_dir():
            shutil.copytree(new, old, symlinks=True, dirs_exist_ok=True)


@dataclass(frozen=True)
class Workplaces:
    """Where the jobs of one group work; with no copy, in the real worktrees."""

    copies: Sequence[PrivateCopy] = ()

    def of(self, root: Path) -> Path:
        return next((copy.path for copy in self.copies if copy.root == root), root)

    def text(self, text: str, root: Path) -> str:
        """Name the job's own workplace; other roots stay as the real worktrees."""
        return re.sub(rf"{re.escape(str(root))}(?![\w-]|\.\w)", lambda _: str(self.of(root)), text)

    def task(self, task: prompts.TaskPrompt) -> prompts.TaskPrompt:
        root = task.write_root
        return prompts.TaskPrompt(task.task, self.text(task.brief, root), self.of(root))

    def result(self, result: _Result) -> _Result:
        def real(text: str) -> str:
            for copy in self.copies:
                text = text.replace(str(copy.path), str(copy.root))
            return text

        return replace(
            result,
            final_text=real(result.final_text),
            files_changed=[real(path) for path in result.files_changed],
            opened_paths=[real(path) for path in result.opened_paths],
        )
