"""Load a phase `VerificationPlan` from git and a record snapshot."""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from orchestra.canon.types import Record
from orchestra.conductor.verification.phase_diff import Unavailable, phase_diff
from orchestra.conductor.verification.plan import (
    VerificationPlan,
    resolve_verification_plan,
    unrunnable_constraints,
)
from orchestra.config.project_config import ProjectConfig, load_project_config_at_revision
from orchestra.score.planning.blueprint import current_blueprint
from orchestra.score.planning.effort import current_effort
from orchestra.score.planning.phase import Phase
from orchestra.tools import Git
from orchestra.tools.errors import ToolError
from orchestra.tuner.evidence.quarantine import active_quarantines, utc_today


def phase_quarantines(
    records: Sequence[Record], repo: Path, store: Path, git_at: Callable[[Path], Git] = Git
) -> frozenset[str]:
    """Quarantines of the store, only when `repo` is the store repository."""
    quarantined = active_quarantines(records, utc_today(), store)
    if not quarantined:
        return quarantined
    try:
        if git_at(repo).common_dir() == git_at(store).common_dir():
            return quarantined
        reason = f"the Landing repo {repo} is not the store repository {store}"
    except ToolError as error:
        reason = f"cannot compare the Landing repo with the store repository: {error}"
    print(f"warning: no quarantine applied to the phase: {reason}", file=sys.stderr)
    return frozenset()


def load_phase_plan(
    records: Sequence[Record],
    phase: Phase,
    *,
    repo: Path,
    base: str,
    head: str,
    config: ProjectConfig,
    quarantined: frozenset[str],
    trust_surface: bool = True,
    git_at: Callable[[Path], Git] = Git,
) -> VerificationPlan | Unavailable:
    effort = current_effort(records, phase.effort)
    if effort is None:
        return Unavailable(f"effort {phase.effort!r} not found for phase {phase.subject!r}")
    diff = phase_diff(git_at(repo), base, head)
    if isinstance(diff, Unavailable):
        return Unavailable(f"{diff.reason} in {repo}")
    unrunnable = unrunnable_constraints(config, records, phase.subject, diff.paths, diff.present)
    if unrunnable:
        return Unavailable("; ".join(unrunnable))
    return resolve_verification_plan(
        config=config,
        records=records,
        phase=phase,
        blueprint=current_blueprint(records, phase.subject),
        changed_paths=diff.paths,
        runnable_paths=diff.present,
        head=head,
        base=base,
        scope="phase",
        kind=effort.kind,
        base_trust_paths=(
            load_project_config_at_revision(repo, diff.fork).trust_surface_paths
            if trust_surface
            else ()
        ),
        quarantined=quarantined,
    )
