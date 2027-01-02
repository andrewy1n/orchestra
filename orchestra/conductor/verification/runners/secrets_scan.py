"""Scan the file versions and commit messages that a push adds to the remote."""

from __future__ import annotations

import time
from collections.abc import Sequence
from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory

from orchestra.tools import CliTool, Git
from orchestra.tools.errors import OrchestraError


class SecretsScanError(OrchestraError, RuntimeError):
    """The secrets scan found a secret or could not run."""


def run_secrets_scan(
    git: Git,
    root: Path,
    revision: str,
    task_commit: str,
    remote: str,
    command: Sequence[str],
    live_output: Path | None = None,
    timeout_s: float | None = None,
) -> None:
    if not command or any(not part for part in command):
        raise SecretsScanError("secrets_scan command is empty")
    deadline = None if timeout_s is None else time.monotonic() + timeout_s
    argv = [part.replace("{root}", str(root)) for part in command]
    range_args = (revision, "--not", f"--remotes={remote}")
    objects = git.rev_list_objects(*range_args)
    types = git.object_types(tuple(dict.fromkeys(oid for oid, _path in objects)))
    blob_entries = [(oid, path) for oid, path in objects if path and types.get(oid) == "blob"]
    contents = git.read_blobs(tuple(dict.fromkeys(oid for oid, _path in blob_entries)))
    by_path: dict[str, list[bytes]] = {}
    for oid, path in blob_entries:
        content = contents.get(oid)
        if content is not None:
            by_path.setdefault(path, []).append(content)
    messages = git.log_messages(*range_args)
    dotfiles = _root_dotfiles(git, task_commit)
    tracked = set(git.tracked_paths(task_commit))
    message_name = _unused_name("orchestra-commit-messages.txt", tracked)
    passes = max((len(versions) for versions in by_path.values()), default=0)
    if messages:
        passes = max(passes, 1)
    if passes == 0:
        passes = 1
    for index in range(passes):
        with TemporaryDirectory(prefix="orchestra-secrets-") as temporary:
            scan_root = Path(temporary)
            for path, versions in sorted(by_path.items()):
                if index < len(versions):
                    _write(scan_root / path, versions[index])
            for path, content in sorted(dotfiles.items()):
                target = scan_root / path
                if not target.exists():
                    _write(target, content)
            if index == 0 and messages:
                _write(scan_root / message_name, "\n".join(messages).encode("utf-8"))
            remaining = None if deadline is None else deadline - time.monotonic()
            if remaining is not None and remaining <= 0:
                raise TimeoutError("secrets scan timed out")
            try:
                result = CliTool(scan_root, timeout=remaining).capture_group(
                    argv, mirror=live_output
                )
            except TimeoutExpired as error:
                raise TimeoutError("secrets scan timed out") from error
            if result.returncode != 0:
                raise SecretsScanError(f"secrets scan exited with code {result.returncode}")


scan_secrets = run_secrets_scan


def _root_dotfiles(git: Git, revision: str) -> dict[str, bytes]:
    listing = git.ls_tree(revision)
    found: list[tuple[str, str]] = []
    for entry in listing.split("\0"):
        if not entry:
            continue
        meta, separator, path = entry.partition("\t")
        if not separator or "/" in path or not Path(path).name.startswith("."):
            continue
        parts = meta.split()
        if len(parts) != 3 or parts[1] != "blob":
            continue
        found.append((path, parts[2]))
    contents = git.read_blobs(tuple(dict.fromkeys(oid for _path, oid in found)))
    return {path: contents[oid] for path, oid in found if oid in contents}


def _unused_name(name: str, tracked: set[str]) -> str:
    if name not in tracked:
        return name
    stem, suffix = name.rsplit(".", 1)
    index = 1
    while True:
        candidate = f"{stem}-{index}.{suffix}"
        if candidate not in tracked:
            return candidate
        index += 1


def _write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
