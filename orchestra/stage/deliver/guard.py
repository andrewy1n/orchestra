"""Detect what an agent job changed that it must not change."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import Future
from dataclasses import dataclass, replace
from fnmatch import fnmatchcase
from pathlib import Path
from typing import TypeVar

from orchestra.canon.fields import record_optional_blank_text
from orchestra.canon.types import Record
from orchestra.score.planning.work_item import WORK_ITEM_TYPE
from orchestra.tools.errors import OrchestraError
from orchestra.tools.git import Git

_Result = TypeVar("_Result")


class UnsafeJob(OrchestraError, RuntimeError):
    """A job changed something it must not; the change stays for a human to inspect."""


def raise_unsafe(futures: Iterable[Future[_Result]]) -> None:
    """Report every unsafe job of a parallel group, ahead of any other failure."""
    if unsafe := [
        str(error) for future in futures if isinstance(error := future.exception(), UnsafeJob)
    ]:
        raise UnsafeJob("\n".join(unsafe))


@dataclass(frozen=True)
class Snapshot:
    head: str
    branch: str | None
    files: Mapping[str, str]
    follows_pull: bool = False
    include_ignored: bool = False


def _content_hash(path: Path) -> str:
    if path.is_symlink():
        return f"link:{os.readlink(path)}"
    if path.is_file():
        return hashlib.sha256(path.read_bytes()).hexdigest()
    return "directory" if path.is_dir() else "absent"


def _is_linked_worktree(path: Path) -> bool:
    return (path / ".git").is_file()


def snapshot(
    root: Path,
    base: str | None = None,
    *,
    follows_pull: bool = False,
    include_ignored: bool = False,
) -> Snapshot:
    """Hash each path of a worktree that differs from `base`, which defaults to HEAD."""
    git = Git(root)
    head = git.head()
    tracked = git.differing_paths(base or head)
    untracked = (
        path
        for path in git.untracked_paths(include_ignored=include_ignored)
        if include_ignored or not _is_linked_worktree(root / path)
    )
    files = {path: _content_hash(root / path) for path in (*tracked, *untracked)}
    return Snapshot(head, git.branch_or_none(), files, follows_pull, include_ignored)


@dataclass(frozen=True)
class Change:
    root: Path
    moves: tuple[str, ...]
    paths: tuple[str, ...]

    def __str__(self) -> str:
        parts = [*self.moves]
        if self.paths:
            parts.append(f"changed {', '.join(self.paths)}")
        return f"in {self.root}: {'; '.join(parts)}"


def _pulled_head(root: Path, before: Snapshot) -> str | None:
    """The new HEAD when the default branch only moved forward to commits that origin has."""
    git = Git(root)
    head = git.head()
    branch = git.branch_or_none()
    if head == before.head or branch is None or branch != before.branch:
        return None
    if git.symbolic_target("refs/remotes/origin/HEAD") != f"origin/{branch}":
        return None
    published = git.resolve(f"refs/remotes/origin/{branch}")
    if published is None:
        return None
    forward = git.is_ancestor(before.head, head) and git.is_ancestor(head, published)
    return head if forward else None


def change_since(root: Path, before: Snapshot) -> Change:
    if not root.is_dir():
        return Change(root, ("the worktree was removed",), ())
    if before.follows_pull and (pulled := _pulled_head(root, before)):
        before = replace(before, head=pulled)
    after = snapshot(root, before.head, include_ignored=before.include_ignored)
    moves: list[str] = []
    if after.head != before.head:
        moves.append(f"HEAD moved from {before.head[:12]} to {after.head[:12]}")
    if after.branch != before.branch:
        moves.append(f"branch changed from {before.branch} to {after.branch}")
    paths = sorted(
        path
        for path in before.files.keys() | after.files.keys()
        if before.files.get(path) != after.files.get(path)
    )
    return Change(root, tuple(moves), tuple(paths))


def outside(paths: Iterable[str], allowed: Sequence[str]) -> tuple[str, ...]:
    return tuple(path for path in paths if not any(fnmatchcase(path, glob) for glob in allowed))


def phase_records(records: Sequence[Record], phase: str) -> dict[str, dict[str, object]]:
    items = [
        record
        for record in records
        if record["record_type"] == WORK_ITEM_TYPE
        and record_optional_blank_text(record, "phase") == phase
    ]
    names = {name for item in items for name in (item["id"], item["subject"])}
    return {
        record["id"]: {key: value for key, value in record.items() if key != "derived"}
        for record in records
        if phase in (record["subject"], record_optional_blank_text(record, "phase"))
        or record["subject"] in names
        or record_optional_blank_text(record, "work_item") in names
    }


def changed_records(
    before: Mapping[str, Mapping[str, object]], after: Mapping[str, Mapping[str, object]]
) -> list[str]:
    return sorted(
        record_id
        for record_id in before.keys() | after.keys()
        if before.get(record_id) != after.get(record_id)
    )


def unique_roots(roots: Iterable[Path]) -> list[Path]:
    return list({root.resolve(): root for root in roots}.values())
