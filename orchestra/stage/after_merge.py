from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.fields import record_optional_text, record_required_text
from orchestra.canon.project import Project
from orchestra.canon.project_config import (
    AREA_TRIGGERS,
    DEFAULT_GATE,
    LevelSpec,
    ProjectConfig,
    ProjectConfigError,
    effective_gate,
    load_project_config_at_revision,
)
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.composer.idea import IdeaError
from orchestra.composer.records import current_area
from orchestra.conductor.landing.landing import LANDING, Landing, read_landing
from orchestra.score.lookups import corrected_ids, current_phases
from orchestra.score.planning.phase import read_phase
from orchestra.stage.repair_ideas import open_repair_ideas
from orchestra.tools.errors import OrchestraError, ToolError
from orchestra.tools.git import Git
from orchestra.tools.github import GitHubGh
from orchestra.tuner.evidence.escapes import ESCAPE_TYPE, earlier_levels
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE, FINDING_TYPE, finding_basis
from orchestra.tuner.evidence.ingest import retry_on_stale_store
from orchestra.tuner.evidence.records import read_finding

POST_MERGE = "post-merge"


class AfterMergeError(OrchestraError):
    pass


class _CommitPulls(GitHubGh):
    def pull_numbers(self, commit: str) -> frozenset[int]:
        repository = self._repository or "{owner}/{repo}"
        data = self._json("api", f"repos/{repository}/commits/{commit}/pulls")
        if not isinstance(data, list):
            raise AfterMergeError("gh api returned no list of pull requests for a commit")
        return frozenset(_pull_number(item) for item in data)


def _pull_number(item: JsonValue) -> int:
    number = item.get("number") if isinstance(item, dict) else None
    if not isinstance(number, int):
        raise AfterMergeError("gh api returned a pull request without a number")
    return number


@dataclass(frozen=True)
class _Failure:
    run: Record
    check: str
    level: str
    trigger: str
    revision: str
    area: str | None


@dataclass(frozen=True)
class _Owner:
    phase: str
    effort: str


def _blocking_failure(
    run: Record, configs: dict[str, ProjectConfig], root: Path
) -> _Failure | None:
    trigger = record_optional_text(run, "trigger")
    if record_required_text(run, "result") != "fail" or trigger not in AREA_TRIGGERS:
        return None
    revision = record_required_text(run, "revision")
    check = record_required_text(run, "check")
    if revision not in configs:
        configs[revision] = load_project_config_at_revision(root, revision)
    config = configs[revision]
    level = config.levels.get(run["subject"])
    if _gate(config, level, check) != "block":
        return None
    area = level.area if level is not None else None
    return _Failure(run, check, run["subject"], trigger, revision, area)


def _gate(config: ProjectConfig, level: LevelSpec | None, check: str) -> str:
    if level is None or check not in level.checks:
        return DEFAULT_GATE
    return effective_gate(config.checks[check], level)


def _local_matches(git: Git, commit: str, landings: Sequence[Landing]) -> list[Landing]:
    lineage = git.text("rev-list", "--parents", "-n", "1", commit).split()
    tree = git.tree_of(commit)
    matches: list[Landing] = []
    for landing in landings:
        head = landing.head_sha or ""
        known = git.resolve(head)
        if head in lineage or (known is not None and git.tree_of(known) == tree):
            matches.append(landing)
    return matches


def _owner(
    records: Sequence[Record], root: Path, config: ProjectConfig, revision: str
) -> _Owner | None:
    corrected = corrected_ids(records)
    landings = [
        landing
        for landing in (
            read_landing(record)
            for record in records
            if record["record_type"] == LANDING and record["id"] not in corrected
        )
        if landing.published
    ]
    if not landings:
        return None
    git = Git(root)
    commit = git.resolve(revision)
    if commit is None:
        raise AfterMergeError(f"cannot resolve revision {revision} to a commit")
    matches = _local_matches(git, commit, landings)
    if not matches:
        numbers = _CommitPulls(root, adapter_config=config.land_config).pull_numbers(commit)
        matches = [landing for landing in landings if landing.number in numbers]
    slugs = {landing.phase for landing in matches}
    if len(slugs) != 1:
        return None
    phase = current_phases(records).get(slugs.pop())
    return None if phase is None else _Owner(phase["subject"], read_phase(phase).effort)


def _failure_owner(
    failure: _Failure,
    by_basis: dict[str, Record],
    records: Sequence[Record],
    root: Path,
    configs: dict[str, ProjectConfig],
) -> _Owner | None:
    if failure.trigger != POST_MERGE:
        return None
    finding = by_basis.get(_basis(failure.run))
    if finding is None:
        return _owner(records, root, configs[failure.revision], failure.revision)
    read = read_finding(finding)
    return _Owner(read.phase, read.effort or "") if read.phase else None


def _escape_key(record: Record) -> tuple[str, str, str]:
    return (
        record_required_text(record, "check"),
        record_required_text(record, "level"),
        record_required_text(record, "revision"),
    )


def _escape(failure: _Failure, owner: _Owner, levels: list[str]) -> JsonObject:
    payload: JsonObject = {
        "check": failure.check,
        "level": failure.level,
        "revision": failure.revision,
        "earlier_levels": list[JsonValue](levels),
        "effort": owner.effort,
        "phase": owner.phase,
    }
    return {"op": "create", "type": ESCAPE_TYPE, "subject": owner.phase, "payload": payload}


def _finding(failure: _Failure, owner: _Owner | None, area: str) -> JsonObject:
    claim = (
        f"Blocking {failure.trigger} check {failure.check} failed "
        f"at level {failure.level} on {failure.revision}"
    )
    payload: JsonObject = {
        "claim": claim,
        "basis": _basis(failure.run),
        "invalidated_when": f"check {failure.check} passes at level {failure.level}",
        "needs": "human",
    }
    if owner is None:
        payload.update(effort="", area=area)
        subject, place = area, f"area {area}"
    else:
        payload.update(effort=owner.effort, phase=owner.phase)
        subject, place = owner.phase, f"phase {owner.phase}"
    body = (
        f"## Evidence\n\n{claim}. See {_basis(failure.run)}.\n\n"
        f"## Consequence\n\nA blocking check fails after merge in {place}.\n\n"
        f"## Follow-up\n\nRepair the failure, then run level {failure.level} again."
    )
    return {
        "op": "create",
        "type": FINDING_TYPE,
        "subject": subject,
        "payload": payload,
        "body": body,
    }


def _basis(run: Record) -> str:
    return f"{CHECK_RUN_TYPE} {run['id']}"


@dataclass(frozen=True)
class _Written:
    existing: list[Record]
    blocking: list[Record]
    problems: list[str]


def failure_findings(project: Project, root: Path, check_runs: Sequence[Record]) -> list[Record]:
    """Write the missing findings for blocking after-merge failures and return the new ones.

    Raises after the write when a failure has no area record to carry its finding.
    """
    written = retry_on_stale_store(lambda: _write_findings(project, root, check_runs))
    try:
        open_repair_ideas(project, written.blocking)
    except IdeaError as error:
        raise AfterMergeError(str(error)) from error
    if written.problems:
        raise AfterMergeError("; ".join(written.problems))
    seen = {record["id"] for record in written.existing}
    return [record for record in project.list(FINDING_TYPE) if record["id"] not in seen]


def _write_findings(project: Project, root: Path, check_runs: Sequence[Record]) -> _Written:
    token = project.change_token()
    records = project.records()
    existing = [record for record in records if record["record_type"] == FINDING_TYPE]
    by_basis = {finding_basis(record): record for record in existing}
    recorded = set(by_basis)
    escaped = {_escape_key(record) for record in records if record["record_type"] == ESCAPE_TYPE}
    configs: dict[str, ProjectConfig] = {}
    operations: list[JsonObject] = []
    problems: list[str] = []
    blocking: list[Record] = []
    try:
        for run in check_runs:
            failure = _blocking_failure(run, configs, root)
            if failure is None:
                continue
            blocking.append(run)
            owner = _failure_owner(failure, by_basis, records, root, configs)
            if owner is not None:
                key = (failure.check, failure.level, failure.revision)
                levels = earlier_levels(
                    records, configs[failure.revision], owner.phase, failure.check
                )
                if levels is not None and key not in escaped:
                    escaped.add(key)
                    operations.append(_escape(failure, owner, levels))
            if _basis(run) in recorded:
                continue
            area = failure.area or ""
            if owner is None and current_area(records, area) is None:
                problems.append(
                    f"check {failure.check} of level {failure.level}: "
                    + (
                        f"composer:area {area!r} does not exist"
                        if area
                        else f"the level declares no area at {failure.revision}"
                    )
                )
                continue
            operations.append(_finding(failure, owner, area))
    except ProjectConfigError as error:
        raise AfterMergeError(str(error)) from error
    except ToolError as error:
        raise AfterMergeError(error.stderr.strip() or str(error)) from error
    project.apply_at_snapshot(operations, token)
    return _Written(existing, blocking, problems)
