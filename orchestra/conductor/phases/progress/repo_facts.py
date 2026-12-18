"""Read the repository facts that the version 2 blueprint rules check paths against."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from orchestra.canon.project_config import load_project_config
from orchestra.canon.types import Record
from orchestra.conductor.landing.landing import phase_place
from orchestra.score.planning.contract_rules import RepoFacts
from orchestra.score.planning.phase import current_phase_model
from orchestra.tools.errors import ToolError
from orchestra.tools.git import Git
from orchestra.tuner.selection.settings import pytest_batches

DEFAULT_BASE = "main"

# Pytest and the bundled test plugins accept these values as separate arguments.
_BATCH_VALUE_OPTIONS = frozenset(
    [
        "-c",
        "-k",
        "-m",
        "-n",
        "-o",
        "-p",
        "-r",
        "-W",
        "--override-ini",
        "--config-file",
        "--numprocesses",
        "--rootdir",
        "--confcutdir",
        "--basetemp",
        "--ignore",
        "--ignore-glob",
        "--deselect",
        "--maxfail",
        "--pdbcls",
        "--capture",
        "--cache-show",
        "--lfnf",
        "--last-failed-no-failures",
        "--durations",
        "--durations-min",
        "--verbosity",
        "--report-chars",
        "--tb",
        "--show-capture",
        "--color",
        "--code-highlight",
        "--pastebin",
        "--junitxml",
        "--junit-xml",
        "--junitprefix",
        "--junit-prefix",
        "--pythonwarnings",
        "--max-warnings",
        "--import-mode",
        "--doctest-report",
        "--doctest-glob",
        "--debug",
        "--assert",
        "--log-level",
        "--log-format",
        "--log-date-format",
        "--log-cli-level",
        "--log-cli-format",
        "--log-cli-date-format",
        "--log-file",
        "--log-file-mode",
        "--log-file-level",
        "--log-file-format",
        "--log-file-date-format",
        "--log-auto-indent",
        "--log-disable",
        "--cov",
        "--cov-report",
        "--cov-config",
        "--cov-fail-under",
        "--cov-precision",
        "--cov-context",
        "--maxprocesses",
        "--max-worker-restart",
        "--dist",
        "--tx",
        "--px",
        "--rsyncdir",
        "--rsyncignore",
        "--testrunuid",
        "--maxschedchunk",
        "--anyio-mode",
        "--force-reruns",
        "--only-rerun",
        "--reruns",
        "--reruns-delay",
        "--reruns-delay-backoff-factor",
        "--rerun-except",
        "--rerun-exclude-path",
        "--reruns-mode",
        "--max-suite-reruns",
    ]
)


def _takes_batch_value(arg: str) -> bool:
    if arg.startswith("--"):
        return arg in _BATCH_VALUE_OPTIONS
    # In a short option group, the first option that takes a value consumes the tail.
    for index, option in enumerate(arg[1:], start=1):
        if f"-{option}" in _BATCH_VALUE_OPTIONS:
            return index == len(arg) - 1
    return False


def _batch_directories(root: Path) -> tuple[str, ...]:
    batches = pytest_batches(load_project_config(root))
    targets: list[str] = []
    for batch in batches:
        args = iter(batch)
        takes_value = False
        for arg in args:
            if arg == "--":
                targets.extend(args)
                break
            if arg.startswith("-") and arg != "-":
                takes_value = _takes_batch_value(arg)
            elif takes_value:
                takes_value = False
            else:
                targets.append(arg)
    return tuple(targets)


def _tree_paths(listing: str) -> tuple[frozenset[str], frozenset[str]]:
    files: set[str] = set()
    directories: set[str] = set()
    for entry in listing.split("\0"):
        _, tab, path = entry.partition("\t")
        if not tab:
            continue
        files.add(path)
        directories.update(
            f"{parent}/" for parent in map(str, PurePosixPath(path).parents) if parent != "."
        )
    return frozenset(files), frozenset(directories)


def build_repo_facts(records: Sequence[Record], phase: str, root: Path) -> RepoFacts | str:
    """The facts at the merge base of HEAD and the Landing base, or one problem that names the cause."""
    model = current_phase_model(phase, records)
    base = DEFAULT_BASE if model is None else phase_place(model, root).base
    try:
        git = Git(root)
        merge_base = git.merge_base("HEAD", base)
        files, directories = _tree_paths(git.ls_tree(merge_base))
        batches = _batch_directories(root)
    except (ToolError, ValueError) as exc:
        return f"blueprint: cannot read repository facts at base {base!r}: {exc}"
    return RepoFacts(base, merge_base, files, directories, batches)
