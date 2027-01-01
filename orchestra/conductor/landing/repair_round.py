"""Parallel repair-round clustering, worktree lanes, and convergence circuit breaker."""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Literal, TypeGuard

from orchestra.canon.check_run import CHECK_RUN_TYPE, CheckRun, check_run_repair, read_check_run
from orchestra.canon.field_values import field_value
from orchestra.canon.job import refuse_job_write
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.conductor.landing.landing import (
    LandingPlace,
    phase_place,
    repair_branch,
    repair_worktree,
)
from orchestra.conductor.landing.repair_limits import DEFAULT_MAX_REPAIR_ROUNDS
from orchestra.conductor.landing.worktree_setup import WorktreeSetupError, add_worktree
from orchestra.conductor.verification.evidence.head_evidence import (
    is_review_run,
    phase_review_runs,
)
from orchestra.conductor.verification.evidence.revision import revision_matches
from orchestra.conductor.verification.repair_pass import (
    REPAIR_OUTCOMES,
    REPAIR_PASS_TYPE,
    RepairPass,
    is_review_failure,
    phase_repair_passes,
    review_check_ids,
)
from orchestra.conductor.verification.repair_proof import proof_summary, read_proof
from orchestra.conductor.verification.review.repair_brief import (
    ArchitectureContext,
    build_repair_brief,
)
from orchestra.conductor.verification.review.reviewer import (
    finding_fingerprint,
    parse_recorded_review,
)
from orchestra.config.project_config import (
    ProjectConfig,
    effective_disposition,
    load_project_config,
)
from orchestra.score.lookups import corrected_ids
from orchestra.score.planning.phase import current_phase_model
from orchestra.tools import Git
from orchestra.tools.errors import OrchestraError, ToolError
from orchestra.tuner.evidence.record_facts import finding_facts

FailureSource = Literal["check", "finding"]
BreakerOutcome = Literal["continue", "stalled", "contract-contradiction"]

REPORT_LIMIT = 2000
_REPORT_TRUNCATED = "... (truncated)"


class RepairRoundError(OrchestraError, RuntimeError):
    """A repair round cannot start or conclude cleanly."""


@dataclass(frozen=True)
class RepairFailure:
    fingerprint: str
    source: FailureSource
    summary: str
    files: tuple[str, ...] = ()
    requirements: tuple[str, ...] = ()


@dataclass(frozen=True)
class RepairLane:
    name: str
    files: tuple[str, ...]
    failures: tuple[RepairFailure, ...]
    requirements: tuple[str, ...]


@dataclass(frozen=True)
class CircuitBreakerDecision:
    tripped: bool
    reason: str
    outcome: BreakerOutcome
    round_number: int
    prior_fingerprints: tuple[str, ...]
    current_fingerprints: tuple[str, ...]


@dataclass(frozen=True)
class RepairPlan:
    phase: str
    round_number: int
    breaker: CircuitBreakerDecision
    lanes: tuple[RepairLane, ...]
    failure_fingerprints: tuple[str, ...]


@dataclass(frozen=True)
class StartedLane:
    name: str
    write_root: str
    branch: str
    files: tuple[str, ...]
    requirements: tuple[str, ...]
    failure_fingerprints: tuple[str, ...]
    brief: str


@dataclass(frozen=True)
class RepairRoundStart:
    phase: str
    round_number: int
    base_revision: str
    breaker: CircuitBreakerDecision
    lanes: tuple[StartedLane, ...]


@dataclass(frozen=True)
class PreservedLane:
    lane: str
    branch: str
    tip: str
    worktree: str


@dataclass(frozen=True)
class RepairRoundEnd:
    phase: str
    round_number: int
    base_revision: str
    result_revision: str
    lanes: tuple[str, ...]
    commits: tuple[str, ...]
    merged_lanes: tuple[str, ...]
    conflict_lane: str
    outcome: str
    record_id: str
    preserved_lanes: tuple[PreservedLane, ...] = ()


def _normalize_path(raw: str) -> str:
    cleaned = raw.strip().replace("\\", "/")
    if not cleaned:
        return ""
    posix = PurePosixPath(cleaned).as_posix()
    return "" if posix in ("", ".") else posix


def _is_object_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _is_string_mapping(value: object) -> TypeGuard[Mapping[str, object]]:
    return isinstance(value, Mapping) and all(
        isinstance(key, str)
        for key in value  # pyright: ignore[reportUnknownVariableType]  # Mapping keys are dynamic until validated.
    )


def _string_tuple(
    value: object, field_name: str, *, normalize_paths: bool = False
) -> tuple[str, ...]:
    if value is None:
        return ()
    if not _is_object_list(value):
        raise ValueError(f"failure field {field_name!r} must be a list of strings")
    items: list[str] = []
    for entry in value:
        if not isinstance(entry, str):
            raise ValueError(f"failure field {field_name!r} must contain only strings")
        text = _normalize_path(entry) if normalize_paths else entry.strip()
        if text:
            items.append(text)
    return tuple(sorted(set(items)))


def parse_failures_json(raw: JsonValue) -> tuple[RepairFailure, ...]:
    """Parse structured failure entries from a JSON list or {'failures': [...]} object."""
    items: object = raw["failures"] if _is_string_mapping(raw) and "failures" in raw else raw
    if not _is_object_list(items):
        raise ValueError("failures JSON must be a list of objects or {'failures': [...]}")
    parsed: list[RepairFailure] = []
    for index, entry in enumerate(items):
        if not _is_string_mapping(entry):
            raise ValueError(f"failures[{index}] must be an object")
        fingerprint = entry.get("fingerprint")
        if not isinstance(fingerprint, str) or not fingerprint.strip():
            raise ValueError(f"failures[{index}].fingerprint must be a non-empty string")
        raw_source = entry.get("source", "check")
        if raw_source not in ("check", "finding"):
            raise ValueError(f"failures[{index}].source must be 'check' or 'finding'")
        source: FailureSource = "check" if raw_source == "check" else "finding"
        raw_summary = entry.get("summary", "")
        if not isinstance(raw_summary, str):
            raise ValueError(f"failures[{index}].summary must be a string")
        files = _string_tuple(entry.get("files"), "files", normalize_paths=True)
        requirements = _string_tuple(entry.get("requirements"), "requirements")
        parsed.append(
            RepairFailure(
                fingerprint=fingerprint.strip(),
                source=source,
                summary=raw_summary.strip() or fingerprint.strip(),
                files=files,
                requirements=requirements,
            )
        )
    return tuple(parsed)


def _open_phase_finding(record: Record, phase: str) -> bool:
    if record["record_type"] != "tuner:finding" or record["lifecycle_state"] != "asserted":
        return False
    finding_phase = field_value(record, "phase")
    return finding_phase == phase


def _failing_phase_check_run(
    record: Record, phase: str, head: str | None, reviews: Mapping[str, CheckRun]
) -> CheckRun | None:
    if record["record_type"] != CHECK_RUN_TYPE:
        return None
    review = reviews.get(record["id"])
    if review is not None:
        failing = review.result == "fail"
        return (
            review
            if failing and (head is None or revision_matches(review.revision, head))
            else None
        )
    if check_run_repair(record):
        run = read_check_run(record)
        if (
            run.phase != phase
            or run.result != "fail"
            or (head is not None and not revision_matches(run.revision, head))
        ):
            return None
        return run
    subject = record["subject"]
    if subject != phase and not subject.startswith((f"{phase}:", f"{phase}-")):
        return None
    run = read_check_run(record)
    if is_review_run(run) or run.result != "fail":
        return None
    if head is not None and not revision_matches(run.revision, head):
        return None
    if subject.startswith(f"{phase}-") and not (run.check and subject == f"{phase}-{run.check}"):
        return None
    return run


def collect_store_failures(
    records: Sequence[Record],
    phase: str,
    *,
    head: str | None = None,
    config: ProjectConfig,
) -> tuple[RepairFailure, ...]:
    """Collect open findings and failing check-runs for a phase (optionally scoped to HEAD)."""
    corrected = corrected_ids(records, snapshot=False)
    reviews = {run.id: run for run in phase_review_runs(records, phase)}
    collected: list[RepairFailure] = []
    for record in records:
        if record["id"] in corrected:
            continue
        if _open_phase_finding(record, phase):
            facts = finding_facts(record)
            collected.append(
                RepairFailure(
                    fingerprint=f"finding:{record['subject']}",
                    source="finding",
                    summary=facts.claim or record["subject"],
                )
            )
        elif run := _failing_phase_check_run(record, phase, head, reviews):
            if not _repairable_check(run, config):
                continue
            collected.extend(_check_failures(run))
    return _dedupe_failures(collected)


def _repairable_check(run: CheckRun, config: ProjectConfig) -> bool:
    """Advisory and outside-the-diff failures report and do not enter a repair round."""
    if run.owner == "outside-the-diff":
        return False
    if not run.check:
        return True
    check = config.checks.get(run.check)
    if check is None:
        raise ValueError(f"check-run names unknown check {run.check!r}")
    return effective_disposition(check) != "advise"


def _check_failures(run: CheckRun) -> list[RepairFailure]:
    """One failure per check, but one per blocking finding of a review.

    The breaker compares fingerprints, so a new finding must not look like the repaired one.
    """
    name = run.check_name
    if run.repair and run.runner and run.replay_revision:
        return [RepairFailure(f"check:{name}", "check", proof_summary(read_proof(run)))]
    observed: dict[str, list[str]] = {}
    if is_review_run(run):
        for finding in parse_recorded_review(run.record.get("body") or "")["findings"]:
            if not finding.get("blocking"):
                continue
            digest = finding_fingerprint(finding)
            summary = f"{finding['task']}: {finding['observed']}"
            observed.setdefault(f"check:{name}:{digest}", []).append(summary)
    if not observed:
        return [RepairFailure(f"check:{name}", "check", f"{name} failed ({run.result})")]
    return [
        RepairFailure(fingerprint, "check", "; ".join(summaries))
        for fingerprint, summaries in observed.items()
    ]


def _dedupe_failures(failures: Sequence[RepairFailure]) -> tuple[RepairFailure, ...]:
    merged: dict[str, RepairFailure] = {}
    for failure in failures:
        fp = failure.fingerprint.strip()
        if not fp:
            continue
        existing = merged.get(fp)
        if existing is None:
            merged[fp] = RepairFailure(
                fingerprint=fp,
                source=failure.source,
                summary=failure.summary,
                files=tuple(
                    sorted(set(_normalize_path(p) for p in failure.files if _normalize_path(p)))
                ),
                requirements=tuple(
                    sorted(set(r.strip() for r in failure.requirements if r.strip()))
                ),
            )
        else:
            merged[fp] = RepairFailure(
                fingerprint=fp,
                source=existing.source,
                summary=existing.summary,
                files=tuple(
                    sorted(
                        set(existing.files)
                        | {_normalize_path(p) for p in failure.files if _normalize_path(p)}
                    )
                ),
                requirements=tuple(
                    sorted(
                        set(existing.requirements)
                        | {r.strip() for r in failure.requirements if r.strip()}
                    )
                ),
            )
    return tuple(merged[key] for key in sorted(merged))


def evaluate_circuit_breaker(
    prior_passes: Sequence[RepairPass],
    current_fingerprints: Sequence[str],
    *,
    review_checks: Collection[str],
    max_rounds: int = DEFAULT_MAX_REPAIR_ROUNDS,
    contract_contradiction: bool = False,
) -> CircuitBreakerDecision:
    """Decide whether the stabilize loop should continue or trip to a Draft PR."""
    if max_rounds <= 0:
        raise ValueError("max_rounds must be a positive integer")
    current = tuple(sorted({fp.strip() for fp in current_fingerprints if fp.strip()}))
    prior = tuple(sorted(set(prior_passes[-1].failure_fingerprints))) if prior_passes else ()
    next_round = (prior_passes[-1].round + 1) if prior_passes else 1

    if contract_contradiction or any(p.outcome == "contract-contradiction" for p in prior_passes):
        return CircuitBreakerDecision(
            tripped=True,
            reason="fix contradicts the Locked Contract",
            outcome="contract-contradiction",
            round_number=next_round,
            prior_fingerprints=prior,
            current_fingerprints=current,
        )
    if not current:
        return CircuitBreakerDecision(
            tripped=False,
            reason="no failures remaining",
            outcome="continue",
            round_number=next_round,
            prior_fingerprints=prior,
            current_fingerprints=(),
        )
    if used_up := _used_up_kind(prior_passes, current, review_checks, max_rounds):
        return CircuitBreakerDecision(
            tripped=True,
            reason=f"max repair rounds ({max_rounds}) reached for {used_up}",
            outcome="stalled",
            round_number=next_round,
            prior_fingerprints=prior,
            current_fingerprints=current,
        )
    last_resolved = bool(prior_passes) and prior_passes[-1].outcome == "resolved"
    if prior and set(prior) <= set(current) and not last_resolved:
        return CircuitBreakerDecision(
            tripped=True,
            reason=f"the last repair round fixed none of its {len(prior)} failures",
            outcome="stalled",
            round_number=next_round,
            prior_fingerprints=prior,
            current_fingerprints=current,
        )
    return CircuitBreakerDecision(
        tripped=False,
        reason="converging",
        outcome="continue",
        round_number=next_round,
        prior_fingerprints=prior,
        current_fingerprints=current,
    )


def _used_up_kind(
    prior_passes: Sequence[RepairPass],
    current: Sequence[str],
    review_checks: Collection[str],
    max_rounds: int,
) -> str:
    """Name the first current kind of failure that has no repair round left."""

    def has_kind(fingerprints: Sequence[str], review: bool) -> bool:
        return any(is_review_failure(item, review_checks) is review for item in fingerprints)

    for label, review in (("review findings", True), ("checks and comments", False)):
        used = sum(has_kind(done.failure_fingerprints, review) for done in prior_passes)
        if has_kind(current, review) and used >= max_rounds:
            return label
    return ""


def cluster_failures(failures: Sequence[RepairFailure]) -> tuple[RepairLane, ...]:
    """Group failures into disjoint parallel lanes by file overlap (Union-Find)."""
    items = _dedupe_failures(failures)
    if not items:
        return ()

    if any(not item.files for item in items):
        all_files = tuple(sorted({path for item in items for path in item.files}))
        all_reqs = tuple(sorted({req for item in items for req in item.requirements}))
        return (
            RepairLane(
                name="lane-1",
                files=all_files,
                failures=items,
                requirements=all_reqs,
            ),
        )

    parent = list(range(len(items)))

    def find(node: int) -> int:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(left: int, right: int) -> None:
        root_l, root_r = find(left), find(right)
        if root_l != root_r:
            parent[root_r] = root_l

    file_owner: dict[str, int] = {}
    for index, item in enumerate(items):
        for path in item.files:
            owner = file_owner.get(path)
            if owner is None:
                file_owner[path] = index
            else:
                union(owner, index)

    groups: dict[int, list[RepairFailure]] = {}
    for index, item in enumerate(items):
        groups.setdefault(find(index), []).append(item)

    raw_lanes: list[
        tuple[tuple[str, str], tuple[str, ...], tuple[RepairFailure, ...], tuple[str, ...]]
    ] = []
    for group in groups.values():
        sorted_failures = tuple(sorted(group, key=lambda f: f.fingerprint))
        files = tuple(sorted({path for item in sorted_failures for path in item.files}))
        reqs = tuple(sorted({req for item in sorted_failures for req in item.requirements}))
        sort_key = (files[0] if files else "", sorted_failures[0].fingerprint)
        raw_lanes.append((sort_key, files, sorted_failures, reqs))

    raw_lanes.sort(key=lambda entry: entry[0])
    return tuple(
        RepairLane(
            name=f"lane-{idx}",
            files=files,
            failures=group_failures,
            requirements=reqs,
        )
        for idx, (_, files, group_failures, reqs) in enumerate(raw_lanes, 1)
    )


def plan_repair_round(
    records: Sequence[Record],
    phase: str,
    *,
    failures: Sequence[RepairFailure] | None = None,
    head: str | None = None,
    max_rounds: int = DEFAULT_MAX_REPAIR_ROUNDS,
    contract_contradiction: bool = False,
    ignored_passes: int = 0,
    config: ProjectConfig,
) -> RepairPlan:
    """Evaluate circuit breaker and cluster failures for the next repair round."""
    if current_phase_model(phase, records) is None:
        raise LookupError(f"phase {phase!r} not found")
    prior = phase_repair_passes(records, phase)
    active_failures = (
        _dedupe_failures(failures)
        if failures is not None
        else collect_store_failures(records, phase, head=head, config=config)
    )
    fingerprints = tuple(item.fingerprint for item in active_failures)
    breaker = evaluate_circuit_breaker(
        prior[ignored_passes:],
        fingerprints,
        review_checks=review_check_ids(config),
        max_rounds=max_rounds,
        contract_contradiction=contract_contradiction,
    )
    breaker = replace(breaker, round_number=prior[-1].round + 1 if prior else 1)
    lanes = () if breaker.tripped else cluster_failures(active_failures)
    return RepairPlan(
        phase=phase,
        round_number=breaker.round_number,
        breaker=breaker,
        lanes=lanes,
        failure_fingerprints=fingerprints,
    )


def _lane_failures_payload(lane: RepairLane) -> JsonValue:
    return [
        {
            "fingerprint": item.fingerprint,
            "source": item.source,
            "summary": item.summary,
            "files": list(item.files),
            "requirements": list(item.requirements),
        }
        for item in lane.failures
    ]


def _phase_worktree(place: LandingPlace) -> Path:
    if not place.worktree.is_dir():
        raise RepairRoundError(f"phase worktree does not exist: {place.worktree}")
    return place.worktree


def phase_head_revision(records: Sequence[Record], repo: Path, phase: str) -> str | None:
    """Resolve the HEAD commit of the phase worktree."""
    phase_model = current_phase_model(phase, records)
    if phase_model is None:
        return None
    place = phase_place(phase_model, repo)
    worktree = _phase_worktree(place)
    return Git(worktree).head()


def start_repair_round(
    project: Project,
    repo: Path,
    phase: str,
    *,
    architecture_context: ArchitectureContext,
    failures: Sequence[RepairFailure] | None = None,
    max_rounds: int = DEFAULT_MAX_REPAIR_ROUNDS,
    contract_contradiction: bool = False,
    ignored_passes: int = 0,
) -> RepairRoundStart:
    """Prepare 1..N lane worktrees and briefs for a repair round if the circuit breaker allows it."""
    records = project.records()
    phase_model = current_phase_model(phase, records)
    if phase_model is None:
        raise LookupError(f"phase {phase!r} not found")
    place = phase_place(phase_model, repo)
    worktree = _phase_worktree(place)
    git = Git(worktree)
    if git.status_porcelain():
        raise RepairRoundError(
            f"phase worktree {worktree} has uncommitted changes; commit or clean before repair round"
        )
    base_revision = git.head()
    plan = plan_repair_round(
        records,
        phase,
        failures=failures,
        head=base_revision,
        max_rounds=max_rounds,
        contract_contradiction=contract_contradiction,
        ignored_passes=ignored_passes,
        config=load_project_config(worktree),
    )
    if plan.breaker.tripped or not plan.lanes:
        return RepairRoundStart(
            phase=phase,
            round_number=plan.round_number,
            base_revision=base_revision,
            breaker=plan.breaker,
            lanes=(),
        )

    started: list[StartedLane] = []
    repo_git = Git(place.repo)
    multi_lane = len(plan.lanes) > 1
    for lane in plan.lanes:
        if multi_lane:
            branch = repair_branch(phase, plan.round_number, lane.name)
            lane_tree = repair_worktree(place, phase, plan.round_number, lane.name)
            if repo_git.resolve(f"refs/heads/{branch}") is None:
                repo_git.create_branch(branch, base_revision)
            if not lane_tree.exists():
                try:
                    add_worktree(place.repo, lane_tree, branch)
                except (WorktreeSetupError, ToolError) as error:
                    raise RepairRoundError(str(error)) from error
            write_root = lane_tree
        else:
            branch = place.branch
            write_root = worktree
        brief = build_repair_brief(
            project,
            write_root,
            phase=phase,
            lane=lane.name,
            touches=lane.files,
            requirements=lane.requirements,
            failures_data=_lane_failures_payload(lane),
            architecture_context=architecture_context,
        )
        started.append(
            StartedLane(
                name=lane.name,
                write_root=str(write_root),
                branch=branch,
                files=lane.files,
                requirements=lane.requirements,
                failure_fingerprints=tuple(item.fingerprint for item in lane.failures),
                brief=brief,
            )
        )
    return RepairRoundStart(
        phase=phase,
        round_number=plan.round_number,
        base_revision=base_revision,
        breaker=plan.breaker,
        lanes=tuple(started),
    )


def _commits_between(git: Git, base_revision: str, target_ref: str) -> list[str]:
    if not git.is_ancestor(base_revision, target_ref):
        return []
    output = git.text("rev-list", "--reverse", f"{base_revision}..{target_ref}")
    return [line.strip() for line in output.splitlines() if line.strip()]


def _cleanup_lanes(
    place: LandingPlace, phase: str, round_number: int, lanes: Sequence[str]
) -> None:
    repo_git = Git(place.repo)
    for lane in lanes:
        lane_tree = repair_worktree(place, phase, round_number, lane)
        if lane_tree.is_dir():
            repo_git.remove_worktree(lane_tree)
        branch = repair_branch(phase, round_number, lane)
        if repo_git.branch_tip(branch) is not None:
            repo_git.delete_branch(branch)


def _clip_report(text: str) -> str:
    stripped = text.strip()
    if len(stripped) <= REPORT_LIMIT:
        return stripped
    return f"{_REPORT_TRUNCATED}\n{stripped[-REPORT_LIMIT:]}"


def _reply_parts(report: str | Sequence[str]) -> tuple[str, ...]:
    if isinstance(report, str):
        return (report,) if report.strip() else ()
    return tuple(part for part in report if part.strip())


def _report_section(lanes: Sequence[str], reports: Mapping[str, str | Sequence[str]]) -> str:
    """Quote each line, so that a heading in a reply cannot start a record section."""
    blocks: list[str] = []
    for lane in lanes:
        parts = [_clip_report(part) for part in _reply_parts(reports.get(lane, ""))]
        if not parts:
            continue
        blocks.append(
            "\n".join(
                f"> {line}".rstrip() for line in [f"**{lane}**", *"\n\n".join(parts).splitlines()]
            )
        )
    return "\n## Repair report\n\n" + "\n\n".join(blocks) + "\n" if blocks else ""


def end_repair_round(
    project: Project,
    repo: Path,
    phase: str,
    *,
    round_number: int,
    base_revision: str,
    lanes: Sequence[str],
    failure_fingerprints: Sequence[str],
    addressed: Sequence[str] = (),
    outcome: str = "repaired",
    summary: str = "",
    duration_s: float | None = None,
    integrate: bool = True,
    reports: Mapping[str, str | Sequence[str]] | None = None,
) -> RepairRoundEnd:
    """Optionally integrate repair lanes and log one `conductor:repair-pass`."""
    refuse_job_write(project.store_path)
    if outcome not in REPAIR_OUTCOMES:
        raise ValueError(f"outcome must be one of {', '.join(REPAIR_OUTCOMES)}, got {outcome!r}")
    if round_number <= 0:
        raise ValueError("round_number must be a positive integer")
    lane_names = tuple(name.strip() for name in lanes if name.strip())
    if not lane_names:
        raise ValueError("at least one lane name is required")
    fingerprints = tuple(sorted({fp.strip() for fp in failure_fingerprints if fp.strip()}))
    if not fingerprints:
        raise ValueError("at least one failure fingerprint is required")

    records = project.records()
    phase_model = current_phase_model(phase, records)
    if phase_model is None:
        raise LookupError(f"phase {phase!r} not found")
    prior_passes = phase_repair_passes(records, phase)
    expected_round = (prior_passes[-1].round + 1) if prior_passes else 1
    round_subject = f"{phase}-r{round_number}"
    duplicate_round = any(prior.round == round_number for prior in prior_passes)
    duplicate_subject = any(record["subject"] == round_subject for record in records)
    if round_number != expected_round or duplicate_round or duplicate_subject:
        raise RepairRoundError(f"expected repair round {expected_round}, got {round_number}")
    place = phase_place(phase_model, repo)
    worktree = _phase_worktree(place)
    phase_git = Git(worktree)
    repo_git = Git(place.repo)

    commits: list[str] = []
    merged_lanes: list[str] = []
    conflict_lane = ""
    recorded_outcome = outcome
    preserved_lanes: tuple[PreservedLane, ...] = ()

    if integrate and len(lane_names) > 1:
        if phase_git.status_porcelain():
            raise RepairRoundError(
                f"phase worktree {worktree} has uncommitted changes before merge"
            )
        for lane in lane_names:
            lane_tree = repair_worktree(place, phase, round_number, lane)
            if lane_tree.is_dir() and Git(lane_tree).status_porcelain():
                raise RepairRoundError(
                    f"repair lane worktree {lane_tree} has uncommitted changes; commit before ending round"
                )
            branch = repair_branch(phase, round_number, lane)
            if repo_git.branch_tip(branch) is None:
                raise RepairRoundError(f"repair lane branch {branch!r} not found")
            if not repo_git.is_ancestor(base_revision, branch):
                raise RepairRoundError(
                    f"repair lane branch {branch!r} does not descend from {base_revision}; "
                    "refusing to discard divergent lane commits"
                )
        for lane in lane_names:
            branch = repair_branch(phase, round_number, lane)
            lane_commits = _commits_between(repo_git, base_revision, branch)
            if not lane_commits:
                merged_lanes.append(lane)
                continue
            merge_result = phase_git.merge(branch)
            if not merge_result.clean:
                abort = phase_git.run("merge", "--abort")
                if abort.returncode != 0:
                    raise RepairRoundError(
                        f"git merge --abort failed after conflict on {branch!r}: {abort.stderr.strip()}"
                    )
                conflict_lane = lane
                recorded_outcome = "partial" if merged_lanes else "stalled"
                break
            commits.extend(lane_commits)
            merged_lanes.append(lane)
        _cleanup_lanes(place, phase, round_number, merged_lanes)
        merged = set(merged_lanes)
        preserved: list[PreservedLane] = []
        for lane in lane_names:
            if lane in merged:
                continue
            branch = repair_branch(phase, round_number, lane)
            preserved.append(
                PreservedLane(
                    lane=lane,
                    branch=branch,
                    tip=repo_git.branch_tip(branch) or "",
                    worktree=str(repair_worktree(place, phase, round_number, lane)),
                )
            )
        preserved_lanes = tuple(preserved)
    elif integrate:
        if phase_git.status_porcelain():
            raise RepairRoundError(f"phase worktree {worktree} has uncommitted changes")
        commits.extend(_commits_between(phase_git, base_revision, "HEAD"))
        merged_lanes.extend(lane_names)

    result_revision = phase_git.head()
    unique_commits = tuple(dict.fromkeys(commits))
    addressed_list = tuple(sorted({item.strip() for item in addressed if item.strip()}))

    summary_text = summary.strip()
    if conflict_lane:
        conflict_note = f"Merge conflict integrating repair lane {conflict_lane}; merge aborted."
        summary_text = (
            f"{summary_text}\n\n{conflict_note}".strip() if summary_text else conflict_note
        )
    if preserved_lanes:
        preserved_note = "Preserved unmerged lanes:\n" + "\n".join(
            f"- {item.branch} {item.tip} ({item.worktree})" for item in preserved_lanes
        )
        summary_text = f"{summary_text}\n\n{preserved_note}"
    if not summary_text:
        summary_text = (
            f"Repair round {round_number} ({recorded_outcome}) across {', '.join(lane_names)}."
        )

    payload: JsonObject = {
        "phase": phase,
        "effort": phase_model.effort,
        "round": round_number,
        "base_revision": base_revision,
        "result_revision": result_revision,
        "lanes": list(lane_names),
        "commits": list(unique_commits),
        "failure_fingerprints": list(fingerprints),
        "addressed": list(addressed_list),
        "outcome": recorded_outcome,
    }
    if duration_s is not None:
        payload["duration_s"] = duration_s

    record = project.create(
        record_type=REPAIR_PASS_TYPE,
        subject=round_subject,
        payload=payload,
        body=f"## Summary\n\n{summary_text}\n{_report_section(lane_names, reports or {})}",
    )
    return RepairRoundEnd(
        phase=phase,
        round_number=round_number,
        base_revision=base_revision,
        result_revision=result_revision,
        lanes=lane_names,
        commits=unique_commits,
        merged_lanes=tuple(merged_lanes),
        conflict_lane=conflict_lane,
        outcome=recorded_outcome,
        record_id=record["id"],
        preserved_lanes=preserved_lanes,
    )
