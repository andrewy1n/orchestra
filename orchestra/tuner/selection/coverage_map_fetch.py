"""Fetch the newest coverage map that scheduled CI uploaded."""

from __future__ import annotations

import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from orchestra.tools import Git, ToolError, ToolNotFoundError
from orchestra.tools.errors import OrchestraError
from orchestra.tools.github import GitHubGh
from orchestra.tuner.selection.coverage_map import (
    MAP_FILENAME,
    CoverageMapError,
    read_coverage_map,
)

ARTIFACT = "coverage-map"


class CoverageMapFetchError(OrchestraError, RuntimeError):
    def __init__(self, reason: str, detail: str = "") -> None:
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


def _download(client: GitHubGh, run: int, directory: Path) -> Path:
    try:
        client.download_artifact(run, ARTIFACT, directory)
    except ToolNotFoundError:
        raise
    except ToolError as error:
        raise CoverageMapFetchError(
            "missing-artifact", f"run {run}: {error.stderr.strip() or error}"
        ) from error
    source = directory / MAP_FILENAME
    if not source.is_file():
        raise CoverageMapFetchError("missing-artifact", f"run {run} has no {MAP_FILENAME}")
    return source


def _stored_is_newer(root: Path, stored: Path, fetched_commit: str) -> bool:
    try:
        commit = read_coverage_map(stored).commit
    # nosemgrep: orchestra.fail-loud-except -- an unreadable stored map is not newer, so replace it
    except CoverageMapError:
        return False
    git = Git(root)
    if commit == fetched_commit or None in (git.resolve(commit), git.resolve(fetched_commit)):
        return False
    return git.is_ancestor(fetched_commit, commit)


def fetch_coverage_map(
    root: Path, store_dir: Path, *, workflow: str, branch: str, gh: GitHubGh | None = None
) -> Path:
    """Store the map from the latest successful run, unless the stored map is newer."""
    client = gh or GitHubGh(root)
    try:
        run = client.latest_successful_run(workflow, branch)
        if run is None:
            raise CoverageMapFetchError("no-scheduled-run", f"{workflow} on {branch}")
        with TemporaryDirectory() as temp:
            source = _download(client, run, Path(temp))
            fetched = read_coverage_map(source)
            store_dir.mkdir(parents=True, exist_ok=True)
            destination = store_dir / MAP_FILENAME
            if _stored_is_newer(root, destination, fetched.commit):
                return destination
            staged = store_dir / f".{MAP_FILENAME}.tmp"
            shutil.copyfile(source, staged)
            staged.replace(destination)
    except ToolNotFoundError as error:
        raise CoverageMapFetchError("gh-missing", str(error)) from error
    except ToolError as error:
        raise CoverageMapFetchError("gh-failed", error.stderr.strip() or str(error)) from error
    return destination
