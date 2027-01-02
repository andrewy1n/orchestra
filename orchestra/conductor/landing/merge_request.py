"""The human request associated with one published head in a deliver directory."""

from __future__ import annotations

import fcntl
import os
import re
import tempfile
from contextlib import suppress
from pathlib import Path

from orchestra.tools.errors import OrchestraError

_REQUEST_NAME = "merge-request"
_HEAD = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")


class MergeRequestError(OrchestraError, ValueError):
    pass


def _validate_head(head: str) -> None:
    if not _HEAD.fullmatch(head):
        raise MergeRequestError("merge request requires a full commit SHA")


def read_merge_request(directory: Path) -> str | None:
    """Read the requested head. An absent request returns None."""
    path = directory / _REQUEST_NAME
    try:
        # nosemgrep: orchestra.fail-loud-suppress -- an absent file means no merge request
        with suppress(FileNotFoundError):
            head = path.read_text(encoding="ascii").removesuffix("\n")
            _validate_head(head)
            return head
    except UnicodeError as error:
        raise MergeRequestError(f"{path}: invalid merge request") from error
    return None


def write_merge_request(directory: Path, head: str) -> None:
    _validate_head(head)
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / ".merge-request.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        descriptor, name = tempfile.mkstemp(dir=directory, prefix=".merge-request.")
        temporary = Path(name)
        try:
            with os.fdopen(descriptor, "w", encoding="ascii") as handle:
                handle.write(head + "\n")
            temporary.replace(directory / _REQUEST_NAME)
        finally:
            temporary.unlink(missing_ok=True)


def remove_merge_request(directory: Path, head: str, *, refuse_mismatch: bool = False) -> bool:
    """Remove the request if it still covers the supplied head."""
    _validate_head(head)
    if not directory.exists():
        return False
    with (directory / ".merge-request.lock").open("ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        requested = read_merge_request(directory)
        if requested != head:
            if refuse_mismatch and requested is not None:
                raise MergeRequestError(f"stale head {head}; the merge request is for {requested}")
            return False
        (directory / _REQUEST_NAME).unlink()
        return True
