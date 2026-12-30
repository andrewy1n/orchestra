from __future__ import annotations

import os
import re
import stat
import tempfile
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.phases.progress.repair_settle import Settlement, settle_check_repairs
from orchestra.config.project_config import ProjectConfigError, load_project_config
from orchestra.stage.after_merge import failure_findings
from orchestra.tools.cli_tool import RunFn, run_subprocess
from orchestra.tools.errors import OrchestraError, ToolError
from orchestra.tools.github import GitHubGh
from orchestra.tuner.evidence.ingest import bundle_check_runs, ingest_bundles

_FULL_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_ARTIFACT_PREFIX = "tuner-bundle"

gh_run: RunFn = run_subprocess


class FetchError(OrchestraError, ValueError):
    pass


@dataclass(frozen=True)
class Commit:
    sha: str


@dataclass(frozen=True)
class Ingested:
    written: list[Record]
    findings: list[Record]
    repairs: tuple[Settlement, ...] = ()


def ingest_results(project: Project, root: Path, source: Path | Commit) -> Ingested:
    revision = source.sha if isinstance(source, Commit) else None
    with _bundle_files(root, source) as bundles:
        written = ingest_bundles(project, root, bundles, revision)
        runs = {run["id"]: run for path in bundles for run in bundle_check_runs(project, path)}
        repairs = settle_check_repairs(project, root)
        return Ingested(written, failure_findings(project, root, list(runs.values())), repairs)


@contextmanager
def _bundle_files(root: Path, source: Path | Commit) -> Generator[Sequence[Path], None, None]:
    if isinstance(source, Path):
        yield (source,)
        return
    with tempfile.TemporaryDirectory(prefix="orchestra-bundles-") as directory:
        yield _fetch(root, source.sha, Path(directory))


def _workflow_files(root: Path) -> tuple[GitHubGh, tuple[str, ...]]:
    try:
        config = load_project_config(root)
        client = GitHubGh(root, adapter_config=config.land_config, run=gh_run)
    except (ProjectConfigError, ToolError) as error:
        raise FetchError(str(error)) from error
    names = dict.fromkeys(PurePosixPath(path).name for path in config.ci.workflows.values())
    if not names:
        raise FetchError("orchestra.toml names no ci.workflows file")
    return client, tuple(names)


def _fetch(root: Path, sha: str, directory: Path) -> list[Path]:
    if not _FULL_SHA.fullmatch(sha):
        raise FetchError(f"--commit needs a full commit sha, got {sha!r}")
    client, workflows = _workflow_files(root)
    try:
        return _download(client, workflows, sha, directory)
    except (ToolError, OSError) as error:
        raise FetchError(str(error)) from error


def _download(client: GitHubGh, workflows: Sequence[str], sha: str, directory: Path) -> list[Path]:
    runs = [
        run
        for workflow in workflows
        for run in client.workflow_runs(workflow, sha)
        if run.status == "completed"
    ]
    if not runs:
        raise FetchError(f"no finished run of {', '.join(workflows)} for commit {sha}")
    found = [
        (run.number, artifact)
        for run in runs
        for artifact in client.run_artifacts(run.number)
        if artifact.name.startswith(_ARTIFACT_PREFIX)
    ]
    if not found:
        raise FetchError(f"no {_ARTIFACT_PREFIX} artifact on the finished runs for commit {sha}")
    for number, artifact in found:
        if artifact.expired:
            raise FetchError(f"artifact {artifact.name} of run {number} has expired")
    bundles: list[Path] = []
    for index, (number, artifact) in enumerate(found):
        target = directory / f"run-{number}-{index}"
        client.download_artifact(number, artifact.name, target)
        files = _json_files(target)
        if not files:
            raise FetchError(f"artifact {artifact.name} of run {number} holds no JSON file")
        bundles.extend(files)
    return bundles


def _unreadable(error: OSError) -> None:
    raise error


def _json_files(directory: Path) -> list[Path]:
    paths = (
        Path(parent) / name
        for parent, _, names in os.walk(directory, onerror=_unreadable)
        for name in names
        if name.endswith(".json")
    )
    return sorted(path for path in paths if stat.S_ISREG(path.lstat().st_mode))
