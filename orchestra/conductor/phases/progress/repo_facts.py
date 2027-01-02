"""Read the repository facts that the version 2 blueprint rules check paths against."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.types import Record
from orchestra.config.project_config import (
    CONFIG_PATH,
    ProjectConfig,
    ProjectConfigError,
    load_project_config,
)
from orchestra.score.planning.contract_rules import (
    ProofForms,
    RepoFacts,
    command_programs,
)
from orchestra.score.planning.phase import current_phase_model, landing_base_ref
from orchestra.tools.errors import ToolError
from orchestra.tools.git import Git
from orchestra.tuner.selection.settings import pytest_batches


@dataclass(frozen=True)
class RepoFactsResult:
    facts: RepoFacts | str
    config: ProjectConfig | None


def _batch_directories(config: ProjectConfig) -> tuple[str, ...]:
    targets: list[str] = []
    for batch in pytest_batches(config):
        previous = ""
        for arg in batch:
            if not arg.startswith("-") and previous != "--ignore":
                target = arg.rstrip("/").removeprefix("./")
                if target:
                    targets.append(target)
            previous = arg
    return tuple(targets)


def _proof_forms(config: ProjectConfig) -> ProofForms:
    programs: set[str] = set()
    for check in config.checks.values():
        if check.command is not None:
            programs.update(command_programs(check.command))
    return ProofForms(
        test_paths=config.verification.test_paths,
        check_ids=frozenset(config.checks),
        programs=frozenset(programs),
    )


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


def build_repo_facts_result(
    records: Sequence[Record], phase: str, root: Path, *, base_revision: str | None = None
) -> RepoFactsResult:
    model = current_phase_model(phase, records)
    base = landing_base_ref(model)
    try:
        top = Git(root).root()
        git = Git(top)
        merge_base = git.merge_base("HEAD", base_revision or base)
        files, directories = _tree_paths(git.ls_tree(merge_base, include_trees=True))
    except (ToolError, ValueError) as exc:
        return RepoFactsResult(
            f"blueprint: cannot read repository facts at base {base!r}: {exc}", None
        )
    try:
        config = load_project_config(top)
    except ProjectConfigError as exc:
        problem = f"blueprint: cannot read {top / CONFIG_PATH}: {exc}"
        facts = RepoFacts(base, merge_base, files, directories, None, problem, None)
        return RepoFactsResult(facts, None)
    proof_forms = _proof_forms(config)
    try:
        batches = _batch_directories(config)
    except ValueError as exc:
        problem = f"blueprint: cannot read {top / CONFIG_PATH}: {exc}"
        facts = RepoFacts(base, merge_base, files, directories, None, problem, proof_forms)
        return RepoFactsResult(facts, config)
    facts = RepoFacts(base, merge_base, files, directories, batches, None, proof_forms)
    return RepoFactsResult(facts, config)


def build_repo_facts(
    records: Sequence[Record], phase: str, root: Path, *, base_revision: str | None = None
) -> RepoFacts | str:
    """The facts at the merge base of HEAD and the Landing base, or one problem that names the cause."""
    return build_repo_facts_result(records, phase, root, base_revision=base_revision).facts
