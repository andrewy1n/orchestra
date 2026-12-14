"""Run phase-verify, the review and the repair rounds until both pass."""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal, TypeGuard

from orchestra.canon.check_run import CheckRun, read_check_runs
from orchestra.canon.project_config import CheckSpec, load_project_config
from orchestra.canon.sections import body_section
from orchestra.canon.types import JsonValue
from orchestra.conductor.landing.repair_round import (
    RepairFailure,
    StartedLane,
    end_repair_round,
    start_repair_round,
)
from orchestra.conductor.verification.evidence.revision import revision_matches
from orchestra.conductor.verification.levels import job, quarantine
from orchestra.conductor.verification.levels.calibration import phase_calibration
from orchestra.conductor.verification.levels.collect import collect_run
from orchestra.conductor.verification.levels.record_input import record_input_check
from orchestra.conductor.verification.levels.records import write_check_run
from orchestra.conductor.verification.repair_pass import phase_repair_passes
from orchestra.conductor.verification.review.review_brief import build_review_brief
from orchestra.conductor.verification.review.reviewer import parse_reviewer_output
from orchestra.score.lookups import direct_corrected_ids
from orchestra.stage.deliver import prompts
from orchestra.stage.deliver.context import JobFailed, Run, commit_tree, require
from orchestra.stage.deliver.evidence import blocker_in
from orchestra.stage.deliver.guard import raise_unsafe
from orchestra.stage.deliver.progress import excerpt_text, json_object, json_strings
from orchestra.tools.git import Git
from orchestra.tuner.catalog.select import SelectedCheck, select_checks
from orchestra.tuner.evidence.digests import cache_key
from orchestra.tuner.evidence.quarantine import QUARANTINE_TYPE

TRIGGER = "phase-verify"
OUTPUT_LIMIT = 6000
_LEVELS_STATE = "levels.json"
_REPAIR_STATE = "repair.json"


@dataclass(frozen=True)
class ResponseScope:
    earlier_passes: int
    requested: tuple[JsonValue, ...]


@dataclass(frozen=True)
class _Round:
    number: int
    base_revision: str
    lanes: tuple[StartedLane, ...]


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def _is_array(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _bad_state(path: Path) -> JobFailed:
    return JobFailed(f"{path} is not valid; delete it to start that step again")


def _read_state(path: Path) -> dict[str, object] | None:
    if not path.is_file():
        return None
    try:
        value: object = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise _bad_state(path) from error
    if not _is_object(value):
        raise _bad_state(path)
    return value


def _state_text(state: dict[str, object], key: str, path: Path) -> str:
    value = state.get(key)
    if not isinstance(value, str) or not value:
        raise _bad_state(path)
    return value


def _selected(run: Run) -> tuple[SelectedCheck, ...]:
    tree = run.ready.place.worktree
    quarantined = quarantine.quarantined_from(tree, lambda: run.project.list(QUARANTINE_TYPE))
    return select_checks(load_project_config(tree), TRIGGER, quarantined)


def _runs_at(run: Run, revision: str) -> dict[str, CheckRun]:
    """The latest phase-verify run of each check at a revision."""
    records = run.ordered_records()
    corrected = direct_corrected_ids(records)
    found = [
        check_run
        for check_run in read_check_runs(records)
        if check_run.id not in corrected
        and check_run.phase == run.phase
        and check_run.trigger == TRIGGER
        and revision_matches(check_run.revision, revision)
    ]
    return {check_run.check_name: check_run for check_run in found}


def _started_run(run: Run, head: str, only_checks: Sequence[str] | None = None) -> str:
    tree = run.ready.place.worktree
    state_path = run.progress.directory / _LEVELS_STATE
    state = _read_state(state_path)
    wanted = None if only_checks is None else sorted(only_checks)
    if (
        state is not None
        and _state_text(state, "revision", state_path) == head
        and state.get("only_checks") == wanted
    ):
        run_id = _state_text(state, "run_id", state_path)
        known = (tree / ".suite" / "levels" / run_id).is_dir()
        if known and job.poll(tree, run_id).get("reason") != "crashed":
            return run_id
    kind, domain = phase_calibration(run.project.records(), run.phase)
    run_id = job.start(
        tree,
        TRIGGER,
        head,
        run.ready.place.base,
        run.project.project_root,
        kind=kind,
        domain=domain,
        phase=run.phase,
        only_checks=only_checks,
    )
    state_path.write_text(
        json.dumps(
            {
                "run_id": run_id,
                "revision": head,
                "worktree": str(tree),
                "only_checks": wanted,
            }
        ),
        encoding="utf-8",
    )
    return run_id


def _blocking_checks(run: Run) -> tuple[SelectedCheck, ...]:
    return tuple(
        item for item in _selected(run) if item.check.kind != "review" and item.gate == "block"
    )


def _surface_checks(run: Run) -> tuple[SelectedCheck, ...]:
    return tuple(
        item for item in _selected(run) if item.check.kind != "review" and item.gate != "block"
    )


def _previous_verify_revision(run: Run, head: str) -> str | None:
    git = Git(run.ready.place.worktree)
    for check_run in reversed(read_check_runs(run.ordered_records())):
        if check_run.phase != run.phase or check_run.trigger != TRIGGER:
            continue
        revision = git.resolve(check_run.revision)
        if revision is None or revision == head or not git.is_ancestor(revision, head):
            continue
        return revision
    return None


def _reuse_unchanged(run: Run, head: str) -> None:
    """Record a pass at `head` when a cached blocking check has the same cache key."""
    previous = _previous_verify_revision(run, head)
    if previous is None:
        return
    tree = run.ready.place.worktree
    base = run.ready.place.base
    earlier = _runs_at(run, previous)
    current = _runs_at(run, head)
    for item in _blocking_checks(run):
        if item.check.id in current or not item.check.cache:
            continue
        prior = earlier.get(item.check.id)
        if prior is None or prior.result != "pass":
            continue
        before = cache_key(tree, item.check, previous, base=base)
        after = cache_key(tree, item.check, head, base=base)
        if before is None or before != after:
            continue
        _write_reused(run, item, head, prior, before)


def _write_reused(run: Run, item: SelectedCheck, head: str, prior: CheckRun, digest: str) -> None:
    check: CheckSpec = item.check
    write_check_run(
        run.project,
        phase=run.phase,
        effort=run.ready.phase.effort,
        check=check,
        trigger=TRIGGER,
        levels=item.levels,
        revision=head,
        result="pass",
        exit_code=0,
        duration_s=0,
        body=prior.record.get("body") or "",
        execution_digest=digest,
        scope_digest=digest,
        reused_from=prior.id,
    )


def _run_levels(run: Run, head: str, only_checks: Sequence[str] | None = None) -> bool:
    tree = run.ready.place.worktree
    run_id = _started_run(run, head, only_checks)
    run.progress.event(f"{TRIGGER}: running at {head[:12]}")
    state = job.poll(tree, run_id)
    waiting: str | None = None
    while state["state"] == job.RUNNING:
        queued = state.get("queued_check")
        if isinstance(queued, str) and queued != waiting:
            run.progress.event(f"{TRIGGER}: {queued} queued for host verification")
            waiting = queued
        elif queued is None and waiting is not None:
            run.progress.event(f"{TRIGGER}: {waiting} left the verification queue")
            waiting = None
        time.sleep(run.settings.poll_interval_s)
        state = job.poll(tree, run_id)
    (run.progress.directory / _LEVELS_STATE).unlink(missing_ok=True)
    if state.get("reason") != "completed":
        raise JobFailed(f"{TRIGGER} run {run_id} did not complete: {state.get('reason')}")
    collected = collect_run(
        run.project, tree, run_id, state, phase=run.phase, effort=run.ready.phase.effort
    )
    return collected.blocked


def _blocked(run: Run, head: str) -> bool:
    """True when a blocking check failed at `head`; recorded results are not run again."""
    checks = _blocking_checks(run)
    _reuse_unchanged(run, head)
    recorded = _runs_at(run, head)
    missing = [item.check.id for item in checks if item.check.id not in recorded]
    if not missing:
        blocked = any(recorded[item.check.id].result not in ("pass", "skip") for item in checks)
    else:
        blocked = _run_levels(run, head, missing)
    summary = f"{TRIGGER}: {'blocking checks failed' if blocked else 'no blocking failure'}"
    run.progress.event(summary)
    run.progress.structured_event(
        "VERIFY",
        summary,
        group=TRIGGER,
        scope=run.phase,
        issue="blocked" if blocked else None,
        excerpt=excerpt_text(summary) if blocked else None,
        fields=json_object(revision=head, blocked=blocked),
    )
    return blocked


def _judgments(text: str) -> str:
    return "; ".join(
        f"{finding.get('requirement') or finding['task']}: {finding['observed']}"
        for finding in parse_reviewer_output(text)["findings"]
        if finding["severity"] == "judgment" and finding.get("blocking")
    )


def _passed_revision(run: Run, head: str, check_id: str) -> str | None:
    records = run.ordered_records()
    corrected = direct_corrected_ids(records)
    git = Git(run.ready.place.worktree)
    for check_run in reversed(read_check_runs(records)):
        if (
            check_run.id not in corrected
            and check_run.phase == run.phase
            and check_run.trigger == TRIGGER
            and check_run.check_name == check_id
            and check_run.result == "pass"
            and (revision := git.resolve(check_run.revision)) is not None
            and git.is_ancestor(revision, head)
        ):
            return revision
    return None


def _review(run: Run, head: str, check_id: str, response: ResponseScope | None) -> tuple[bool, str]:
    """Return whether the review passed, and the blocker when only a human can settle it."""
    recorded = _runs_at(run, head).get(check_id)
    if recorded is None:
        place = run.ready.place
        brief = build_review_brief(
            run.project,
            place.worktree,
            base=place.base,
            phase_head=head,
            phase=run.phase,
            architecture_context=run.architecture_context,
            since=_passed_revision(run, head, check_id) if response else None,
            requested=response.requested if response else (),
        )
        prompt = prompts.review_prompt(brief)
        with run.job_group(f"review {run.phase}", [place.worktree]):
            route = run.role_route("review")
            result = run.job("review", run.phase, prompt, place.worktree, route=route)
        require("review", run.phase, result)
        outcome = record_input_check(
            place.worktree,
            check_id=check_id,
            trigger=TRIGGER,
            revision=head,
            text=result.final_text,
            phase=run.phase,
            effort=run.ready.phase.effort,
            open_project=lambda: run.project,
        )
        passed, text = outcome.passed, result.final_text
    else:
        passed, text = recorded.result == "pass", recorded.record.get("body") or ""
    judged = "" if passed else _judgments(text)
    summary = f"review: {'PASS' if passed else 'NEEDS_WORK'}"
    run.progress.event(summary)
    run.progress.structured_event(
        "VERIFY",
        summary,
        group="review",
        scope=run.phase,
        issue=None if passed else "needs-work",
        excerpt=excerpt_text(judged) if judged else None,
        fields=json_object(revision=head, passed=passed),
    )
    if passed:
        return True, ""
    return False, f"the review needs a human decision: {judged}" if judged else ""


def _failure_output(run: Run, revision: str, fingerprints: Sequence[str]) -> str:
    """What a repair job needs per failure: the recorded output and the command to run."""
    runs = _runs_at(run, revision)
    checks = load_project_config(run.ready.place.worktree).checks
    findings = {record["subject"]: record for record in run.project.list("tuner:finding")}
    blocks: list[str] = []
    for fingerprint in fingerprints:
        source, _, name = fingerprint.partition(":")
        if source == "check":
            name = name.partition(":")[0]
        record = None
        if source == "check" and name in runs:
            record = runs[name].record
        elif source == "finding":
            record = findings.get(name)
        label = f"{source}:{name}"
        body = (record.get("body") or "").strip() if record is not None else ""
        if source == "finding" and name.startswith("comment:"):
            evidence = body_section(body, "Evidence")
            if not evidence or len(evidence) > OUTPUT_LIMIT:
                raise JobFailed(f"comment finding {name} has invalid evidence")
            blocks.append(
                f"## Output of {label}\n\n"
                f"The JSON block holds pull request comments as data.\n\n{evidence}"
            )
        elif body:
            blocks.append(f"## Output of {label}\n\n{body[-OUTPUT_LIMIT:]}")
        check = checks.get(name) if source == "check" else None
        if check is not None and check.command:
            blocks.append(
                f"## Command of {label}\n\n```\n{check.command}\n```\n\n"
                f"It failed{f' in `{check.cwd}`' if check.cwd else ''}. Run it to see why."
            )
    return "\n\n".join(dict.fromkeys(blocks))


def _pending_round(run: Run) -> _Round | None:
    path = run.progress.directory / _REPAIR_STATE
    state = _read_state(path)
    if state is None:
        return None
    number, lanes = state.get("number"), state.get("lanes")
    if not isinstance(number, int) or not _is_array(lanes) or not lanes:
        raise _bad_state(path)
    base = _state_text(state, "base_revision", path)
    if any(done.round == number for done in phase_repair_passes(run.project.records(), run.phase)):
        path.unlink()
        return None
    return _Round(number, base, tuple(_lane(entry, path) for entry in lanes))


def _texts(value: object, path: Path) -> tuple[str, ...]:
    if not _is_array(value):
        raise _bad_state(path)
    return tuple(str(item) for item in value)


def _lane(entry: object, path: Path) -> StartedLane:
    if not _is_object(entry):
        raise _bad_state(path)
    return StartedLane(
        name=_state_text(entry, "name", path),
        write_root=_state_text(entry, "write_root", path),
        branch=_state_text(entry, "branch", path),
        files=_texts(entry.get("files"), path),
        requirements=_texts(entry.get("requirements"), path),
        failure_fingerprints=_texts(entry.get("failure_fingerprints"), path),
        brief=_state_text(entry, "brief", path),
    )


def _repair_lanes(run: Run, current: _Round) -> str | None:
    def prompt_of(lane: StartedLane, extra: str = "") -> str:
        output = _failure_output(run, current.base_revision, lane.failure_fingerprints)
        brief = "\n\n".join(part for part in (lane.brief, output, extra) if part)
        return prompts.repair_prompt(lane.name, brief, Path(lane.write_root))

    def work(lane: StartedLane, prompt: str, root: Path) -> str | None:
        name = f"r{current.number}-{lane.name}"
        done = run.job("repair", name, prompt, root, route=run.role_route("repair"))
        result = require("repair", name, done)
        return blocker_in(result.final_text, lane.name) or None

    first = [prompt_of(lane) for lane in current.lanes]
    group = f"repair r{current.number}"
    roots = [Path(lane.write_root) for lane in current.lanes]
    with run.parallel_group(group, [[root] for root in roots]) as places:
        with ThreadPoolExecutor(max_workers=len(roots)) as pool:
            futures = [
                pool.submit(work, lane, places.text(prompt, root), places.of(root))
                for lane, prompt, root in zip(current.lanes, first, roots, strict=True)
            ]
        raise_unsafe(futures)
        stopped = [future.result() for future in futures]
    blockers: list[str] = []
    for lane, blocker in zip(current.lanes, stopped, strict=True):
        message = f"fix({run.phase}): repair round {current.number} {lane.name}"
        refusal = commit_tree(Path(lane.write_root), message)
        for _ in range(run.settings.fix_retries):
            if not refusal:
                break
            note = f"## The commit was refused\n\n{refusal}"
            with run.job_group(f"{group} {lane.name}", [Path(lane.write_root)]):
                blocker = work(lane, prompt_of(lane, note), Path(lane.write_root)) or blocker
            refusal = commit_tree(Path(lane.write_root), message)
        if refusal:
            raise JobFailed(f"repair {lane.name}: commit refused: {refusal}")
        if blocker:
            blockers.append(f"repair {lane.name}: {blocker}")
    return "; ".join(blockers) or None


def _finish_round(run: Run, current: _Round) -> str | None:
    run.progress.update_run(stage="repair")
    blocker = _repair_lanes(run, current)
    comment_round = all(
        name.startswith("finding:comment:")
        for lane in current.lanes
        for name in lane.failure_fingerprints
    )
    changed = [
        lane for lane in current.lanes if Git(Path(lane.write_root)).head() != current.base_revision
    ]
    outcome = "contract-contradiction" if blocker else "repaired"
    if comment_round:
        if blocker:
            blocker = "the repair job reported BLOCKED"
        elif not changed:
            blocker = "the repair job made no changes"
        if blocker:
            outcome = "stalled"
    ended = end_repair_round(
        run.project,
        run.ready.place.repo,
        run.phase,
        round_number=current.number,
        base_revision=current.base_revision,
        lanes=[lane.name for lane in current.lanes],
        failure_fingerprints=[item for lane in current.lanes for item in lane.failure_fingerprints],
        addressed=[
            item
            for lane in changed
            for item in lane.failure_fingerprints
            if not (comment_round and blocker)
        ],
        outcome=outcome,
        summary=blocker or "",
    )
    (run.progress.directory / _REPAIR_STATE).unlink(missing_ok=True)
    summary = f"repair round {current.number}: {ended.outcome}"
    run.progress.event(summary)
    run.progress.structured_event(
        "REPAIR",
        summary,
        group=f"repair-{current.number}",
        scope=run.phase,
        issue=None if ended.outcome == "repaired" else ended.outcome,
        excerpt=excerpt_text(blocker) if blocker else None,
        fields=json_object(round=current.number, outcome=ended.outcome),
    )
    if ended.conflict_lane:
        return f"repair round {current.number}: lane {ended.conflict_lane} did not merge"
    return blocker


def repair(
    run: Run,
    response: ResponseScope | None,
    *,
    failures: Sequence[RepairFailure] | None = None,
) -> str | None:
    options: dict[Literal["failures"], Sequence[RepairFailure]] = {}
    if failures is not None:
        options["failures"] = failures
    started = start_repair_round(
        run.project,
        run.ready.place.repo,
        run.phase,
        architecture_context=run.architecture_context,
        ignored_passes=response.earlier_passes if response else 0,
        **options,
    )
    if started.breaker.tripped:
        return f"repair stopped ({started.breaker.outcome}): {started.breaker.reason}"
    if not started.lanes:
        return "a check or the review did not pass, and the store records no failure to repair"
    current = _Round(started.round_number, started.base_revision, started.lanes)
    (run.progress.directory / _REPAIR_STATE).write_text(
        json.dumps(
            {
                "number": current.number,
                "base_revision": current.base_revision,
                "lanes": [asdict(lane) for lane in current.lanes],
            }
        ),
        encoding="utf-8",
    )
    run.progress.update_run(stage="repair")
    run.progress.event(f"repair round {current.number}: {len(current.lanes)} lane(s)")
    run.progress.structured_event(
        "REPAIR",
        f"repair round {current.number}: {len(current.lanes)} lane(s)",
        group=f"repair-{current.number}",
        scope=run.phase,
        fields=json_object(
            round=current.number,
            lanes=json_strings(lane.name for lane in current.lanes),
        ),
    )
    return _finish_round(run, current)


def contradiction(run: Run) -> str | None:
    for done in phase_repair_passes(run.records_since_the_blueprint(), run.phase):
        if done.outcome == "contract-contradiction":
            return done.summary
    return None


def pending_repair_base(run: Run) -> str | None:
    pending = _pending_round(run)
    return pending.base_revision if pending else None


def resume_repair(run: Run) -> str | None:
    pending = _pending_round(run)
    return _finish_round(run, pending) if pending else None


def _stop(run: Run, blocker: str) -> str:
    run.progress.record_blocked("verify", run.phase, blocker)
    return blocker


def _record_surface(run: Run, head: str) -> None:
    """Run surface checks once at the passing head. Their failure does not block."""
    recorded = _runs_at(run, head)
    missing = [item.check.id for item in _surface_checks(run) if item.check.id not in recorded]
    if missing:
        _run_levels(run, head, missing)


def verify(run: Run, response: ResponseScope | None = None) -> str | None:
    """Return None when phase-verify and the review pass at HEAD, else the blocker."""
    run.progress.update_run(stage="verify")
    if blocker := resume_repair(run):
        return _stop(run, blocker)
    if blocker := contradiction(run):
        return _stop(run, blocker)
    while True:
        run.progress.update_run(stage="verify")
        head = Git(run.ready.place.worktree).head()
        if not _blocked(run, head):
            reviews = [item.check.id for item in _selected(run) if item.check.kind == "review"]
            outcomes = [_review(run, head, check_id, response) for check_id in reviews]
            if all(passed for passed, _ in outcomes):
                _record_surface(run, head)
                return None
            if judged := "; ".join(blocker for _, blocker in outcomes if blocker):
                return _stop(run, judged)
        if blocker := repair(run, response):
            return _stop(run, blocker)
