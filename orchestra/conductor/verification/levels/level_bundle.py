from __future__ import annotations

from pathlib import Path

from orchestra.canon.types import JsonObject
from orchestra.conductor.verification.levels.records import RESULT_BY_STATUS, check_kind
from orchestra.conductor.verification.levels.runner import (
    LAND_TRIGGER,
    SKIP,
    CheckOutcome,
    TriggerRun,
)
from orchestra.config.project_config import ProjectConfig, load_project_config
from orchestra.tools import Git
from orchestra.tuner.evidence.bundle import sign_bundle, write_bundle
from orchestra.tuner.evidence.digests import execution_digest, scope_digest
from orchestra.tuner.evidence.levels import build_check_run_payload


def require_clean_head(root: Path, revision: str) -> str:
    git = Git(root)
    head = git.head()
    if not head or git.resolve(revision) != head:
        raise ValueError(f"a bundle needs the revision at HEAD, got {revision}")
    if git.status_porcelain():
        raise ValueError("a bundle needs a clean worktree")
    return head


def _payload(
    config: ProjectConfig,
    root: Path,
    level: str,
    trigger: str,
    revision: str,
    outcome: CheckOutcome,
) -> JsonObject:
    check = config.checks[outcome.check_id]
    python = config.ci.python or None if trigger == LAND_TRIGGER else None
    return build_check_run_payload(
        subject=level,
        check=check.id,
        kind=check_kind(check),
        trigger=trigger,
        levels=outcome.levels,
        revision=revision,
        result=RESULT_BY_STATUS[outcome.status],
        effort="",
        exit_code=outcome.exit_code,
        duration_s=outcome.duration_s,
        timed_out=outcome.timed_out,
        skip_reason=outcome.reason if outcome.status == SKIP else None,
        execution_digest=execution_digest(check, python),
        scope_digest=scope_digest(root, check.scope, revision),
        new_findings=outcome.new_findings,
        new_fingerprints=outcome.new_fingerprints,
        stale_baseline=outcome.stale_baseline,
        attempts=outcome.attempts,
        flaky=outcome.flaky,
        owner=outcome.owner,
        refreshed=outcome.refreshed,
        failing_node_ids=outcome.failing_node_ids,
        replay_revision=outcome.replay_revision,
    )


def write_level_bundle(
    root: Path,
    run: TriggerRun,
    *,
    level: str,
    trigger: str,
    revision: str,
    key: Path,
    out: Path,
) -> None:
    require_clean_head(root, revision)
    config = load_project_config(root)
    payloads = [
        _payload(config, root, level, trigger, revision, outcome)
        for outcome in run.outcomes
        if outcome.status in RESULT_BY_STATUS
    ]
    write_bundle(out, sign_bundle(payloads, key))
