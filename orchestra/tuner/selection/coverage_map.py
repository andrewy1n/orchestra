"""Build and query a file-level map from pytest coverage contexts."""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile, TemporaryDirectory
from typing import ClassVar

from orchestra.tools import CliTool, Git, JsonValue, ToolError
from orchestra.tools.errors import OrchestraError

MAP_FILENAME = "coverage-map.json"
SCHEMA_VERSION = 1
_SECONDS_PER_DAY = 86400


@dataclass(frozen=True)
class CoverageMap:
    commit: str
    entries: dict[str, tuple[str, ...]]


class CoverageMapBuildError(OrchestraError, RuntimeError):
    pass


class CoverageMapError(OrchestraError, ValueError):
    pass


class _Python(CliTool):
    executable: ClassVar[str] = sys.executable


def _repo_path(value: str) -> bool:
    path = PurePosixPath(value)
    return (
        bool(path.parts)
        and not any(char in value for char in "\\\x00:")
        and not path.is_absolute()
        and ".." not in path.parts
        and path.as_posix() == value
    )


def _relative_path(root: Path, filename: str) -> str | None:
    resolved = (root / filename).resolve()
    if resolved.is_relative_to(root):
        return resolved.relative_to(root).as_posix()
    return None


def _coverage_entries(root: Path, data_file: Path) -> dict[str, set[str]]:
    from coverage import CoverageData

    if not data_file.is_file():
        raise CoverageMapBuildError("pytest did not write coverage data")
    data = CoverageData(basename=str(data_file))
    data.read()
    entries: dict[str, set[str]] = {}
    for filename in data.measured_files():
        source = _relative_path(root, filename)
        if source is None or not _repo_path(source):
            continue
        contexts = {
            context for line in data.contexts_by_lineno(filename).values() for context in line
        }
        for context in contexts:
            node, _, phase = context.rpartition("|")
            test, separator, _ = node.partition("::")
            if separator and phase in {"setup", "run", "teardown"}:
                relative = _relative_path(root, test)
                if relative is not None and _repo_path(relative) and relative.endswith(".py"):
                    entries.setdefault(source, set()).add(relative)
    if not entries:
        raise CoverageMapBuildError("coverage data contains no per-test contexts")
    return entries


def build_coverage_map(
    root: Path,
    destination: Path,
    *,
    pytest_batches: Sequence[Sequence[str]] = ((),),
) -> CoverageMap:
    """Run pytest from root and write the combined map after every batch succeeds."""
    root = root.resolve()
    commit = Git(root).head()
    entries: dict[str, set[str]] = {}
    with TemporaryDirectory() as temp:
        for index, args in enumerate(pytest_batches):
            data_file = Path(temp) / f".coverage.{index}"
            python = _Python(
                root, timeout=None, env={**os.environ, "COVERAGE_FILE": str(data_file)}
            )
            result = python.attempt(
                [
                    "-m",
                    "pytest",
                    "--rootdir=.",
                    "-n",
                    "auto",
                    "-p",
                    "orchestra.tuner.selection.coverage_sqlite",
                    "--cov=.",
                    "--cov-context=test",
                    "--cov-report=",
                    *args,
                ],
                None,
            )
            if result.returncode != 0:
                output = "\n".join(part.strip() for part in (result.stdout, result.stderr) if part)
                raise CoverageMapBuildError(f"pytest exited with {result.returncode}\n{output}")
            for source, tests in _coverage_entries(root, data_file).items():
                entries.setdefault(source, set()).update(tests)
    if not entries:
        raise CoverageMapBuildError("coverage data contains no per-test contexts")
    if Git(root).head() != commit:
        raise CoverageMapBuildError("HEAD changed while building coverage map")
    coverage_map = CoverageMap(
        commit, {source: tuple(sorted(tests)) for source, tests in entries.items()}
    )
    _write_coverage_map(destination, coverage_map)
    return coverage_map


def _write_coverage_map(path: Path, coverage_map: CoverageMap) -> None:
    payload = {
        "schema_version": SCHEMA_VERSION,
        "commit": coverage_map.commit,
        "entries": coverage_map.entries,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as output:
        temporary_path = Path(output.name)
    try:
        temporary_path.write_text(
            json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        temporary_path.replace(path)
    finally:
        temporary_path.unlink(missing_ok=True)


def read_coverage_map(path: Path, *, expected_commit: str | None = None) -> CoverageMap:
    """Read a map, optionally requiring the commit requested by the caller."""
    if not path.is_file():
        raise CoverageMapError(f"no coverage map at {path}; run `orchestra coverage-map fetch`")
    try:
        document: JsonValue = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise CoverageMapError(f"malformed coverage map {path}: {error}") from error
    if not isinstance(document, dict):
        raise CoverageMapError(f"malformed coverage map {path}: invalid map structure")
    version = document.get("schema_version")
    if type(version) is not int or version != SCHEMA_VERSION:
        raise CoverageMapError(f"malformed coverage map {path}: invalid schema version")
    commit = document.get("commit")
    if not isinstance(commit, str) or re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit) is None:
        raise CoverageMapError(f"malformed coverage map {path}: invalid commit")
    raw_entries = document.get("entries")
    if not isinstance(raw_entries, dict) or not raw_entries:
        raise CoverageMapError(f"malformed coverage map {path}: missing or empty entries")

    entries: dict[str, tuple[str, ...]] = {}
    for source, tests in raw_entries.items():
        if not _repo_path(source):
            raise CoverageMapError(f"malformed coverage map {path}: invalid source path")
        if not isinstance(tests, list) or not tests:
            raise CoverageMapError(f"malformed coverage map {path}: invalid test list")
        test_paths: list[str] = []
        for test in tests:
            if not isinstance(test, str) or not _repo_path(test) or not test.endswith(".py"):
                raise CoverageMapError(f"malformed coverage map {path}: invalid test path")
            test_paths.append(test)
        entries[source] = tuple(sorted(set(test_paths)))
    if expected_commit is not None and commit != expected_commit:
        raise CoverageMapError(f"stale coverage map {path}: built at {commit}")
    return CoverageMap(commit, entries)


def require_fresh(
    root: Path, map_path: Path, coverage: CoverageMap, base: str, base_tip: str, max_days: int
) -> None:
    """Fail when ``base`` has moved on more than ``max_days`` past the map's commit."""
    git = Git(root)
    try:
        built = int(git.text("show", "-s", "--format=%ct", coverage.commit).strip())
    except ToolError as error:
        raise CoverageMapError(
            f"coverage map {map_path} was built at {coverage.commit}, which is not in this "
            f"clone; fetch {base}"
        ) from error
    tip = int(git.text("show", "-s", "--format=%ct", base_tip).strip())
    behind_days = (tip - built) / _SECONDS_PER_DAY
    if behind_days > max_days:
        raise CoverageMapError(
            f"coverage map {map_path} is {behind_days:.0f} days behind {base} "
            f"(limit {max_days}); run `orchestra coverage-map fetch`. If the map stays old, "
            f"the scheduled workflow is failing: fix it, or run "
            f"`orchestra coverage-map build --out {map_path}`"
        )


def can_load_tests(path: str, source_roots: Sequence[str]) -> bool:
    """Tell whether a changed file with no map entry can change what tests load.

    A Python file always can. Another file can when it sits inside a source root, where the
    code loads schemas and templates at run time.
    """
    if path.endswith(".py"):
        return True
    return any(PurePosixPath(path).is_relative_to(root) for root in source_roots)
