"""Repeat phase review inputs: prior failed review and affected callers."""

from __future__ import annotations

import ast
from collections.abc import Iterator, Sequence
from pathlib import Path, PurePosixPath

from orchestra.canon.check_run import CHECK_RUN_TYPE, read_check_run
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.project import Project
from orchestra.canon.types import Record
from orchestra.conductor.verification.evidence.head_evidence import latest, phase_review_runs
from orchestra.tools import Git

SKIPPED_DIRS = frozenset({".git", ".worktrees", ".venv", "venv", "node_modules", "__pycache__"})


def prior_failed_review(project: Project, phase: str) -> Record | None:
    try:
        runs = phase_review_runs(project.list(CHECK_RUN_TYPE), phase)
    except RecordShapeError as error:
        raise RuntimeError(f"malformed review check-run {error.record_id}: {error}") from error
    return latest([run.record for run in runs if run.result == "fail" and run.revision])


def scoped_prior_review(
    project: Project, work: Path, phase: str, since: str | None, head: str | None = None
) -> Record | None:
    prior = prior_failed_review(project, phase)
    if prior is None:
        return None
    git = Git(work)
    if head is not None:
        current = git.resolve(head)
        prior_revision = git.resolve(read_check_run(prior).revision)
        if (
            current is None
            or prior_revision is None
            or prior_revision == current
            or not git.is_ancestor(prior_revision, current)
        ):
            return None
    if since is None:
        return prior
    start, reviewed = git.resolve(since), git.resolve(read_check_run(prior).revision)
    if start is None:
        raise RuntimeError(f"{since} does not resolve in {work}")
    if reviewed is None or reviewed == start or not git.is_ancestor(start, reviewed):
        return None
    return prior


def _module_names(path: str) -> list[str]:
    pure = PurePosixPath(path)
    if pure.suffix != ".py":
        return []
    parts = list(pure.with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return [".".join(parts)] if parts else []


def _imports(source: str, path: str = "") -> set[str]:
    found: set[str] = set()
    package = list(PurePosixPath(path).parent.parts) if path else []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                prefix = node.module.split(".") if node.module else []
            elif node.level - 1 > len(package):
                continue
            else:
                prefix = package[: len(package) - (node.level - 1)]
                prefix += node.module.split(".") if node.module else []
            if not prefix:
                continue
            dotted = ".".join(prefix)
            found.add(dotted)
            found.update(f"{dotted}.{alias.name}" for alias in node.names)
    return found


def _python_files(repo: Path) -> Iterator[Path]:
    for path in sorted(repo.rglob("*.py")):
        relative = path.relative_to(repo)
        if not SKIPPED_DIRS.intersection(relative.parts):
            yield path


def _scan(repo: Path) -> tuple[dict[str, set[str]], list[str]]:
    imports: dict[str, set[str]] = {}
    unscanned: list[str] = []
    for path in _python_files(repo):
        relative = path.relative_to(repo).as_posix()
        try:
            imports[relative] = _imports(path.read_text(encoding="utf-8"), relative)
        except (OSError, UnicodeDecodeError, SyntaxError, ValueError):
            unscanned.append(relative)
    return imports, unscanned


def unscanned_files(repo: Path) -> list[str]:
    return _scan(repo)[1]


def _module_paths(module: str) -> set[str]:
    base = module.replace(".", "/")
    return {f"{base}.py", f"{base}/__init__.py"}


def _changed_modules(changed: Sequence[str]) -> set[str]:
    return {name for path in changed for name in _module_names(path)}


def _callers_by_module(repo: Path, modules: set[str]) -> dict[str, list[str]]:
    imports, _ = _scan(repo)
    callers: dict[str, list[str]] = {module: [] for module in modules}
    for relative, imported in imports.items():
        for module in modules:
            if module in imported and relative not in _module_paths(module):
                callers[module].append(relative)
    return callers


def affected_callers(repo: Path, changed: Sequence[str]) -> list[str]:
    callers = _callers_by_module(repo, _changed_modules(changed))
    return sorted({path for paths in callers.values() for path in paths})


def repair_callers(repo: Path, reviewed: str, head: str) -> list[str]:
    """Importers of the Python modules that `reviewed..head` changed."""
    revisions = f"{reviewed}..{head}"
    names = Git(repo).run("diff", "--name-only", "--no-renames", "-z", revisions)
    if names.returncode != 0:
        raise RuntimeError(f"cannot read the repair diff {revisions}: {names.stderr.strip()}")
    return affected_callers(repo, [path for path in names.stdout.split("\0") if path])
