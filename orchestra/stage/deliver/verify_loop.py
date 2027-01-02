"""Run the review, phase-verify and the repair rounds until both pass."""

from __future__ import annotations

import json
import time
from collections.abc import Collection, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Literal, TypeGuard

from orchestra.canon.check_run import CheckRun, read_check_runs
from orchestra.canon.sections import body_section
from orchestra.canon.types import JsonValue, Record
from orchestra.conductor.landing.demo_media import DemoManifest, read_demo_media
from orchestra.conductor.landing.repair_round import (
    RepairFailure,
    StartedLane,
    end_repair_round,
    start_repair_round,
)
from orchestra.conductor.landing.tour_media import TourManifest
from orchestra.conductor.verification.evidence.head_evidence import is_review_run
from orchestra.conductor.verification.evidence.revision import revision_matches
from orchestra.conductor.verification.levels import job, quarantine
from orchestra.conductor.verification.levels.calibration import phase_calibration
from orchestra.conductor.verification.levels.collect import collect_run
from orchestra.conductor.verification.levels.record_input import record_input_check
from orchestra.conductor.verification.repair_pass import RepairPass, phase_repair_passes
from orchestra.conductor.verification.repair_proof import prove_repairs
from orchestra.conductor.verification.review.demo_evidence import (
    DemoEvidenceError,
    capture_demo_evidence,
    record_reviewed_demo,
    reviewed_demo,
)
from orchestra.conductor.verification.review.review_brief import (
    TourBrief,
    VisualBrief,
    build_review_brief,
    demo_brief,
    stage_evidence,
    stage_tour_evidence,
    tour_brief,
    visual_applies,
    visual_brief,
)
from orchestra.conductor.verification.review.review_round import judge_review
from orchestra.conductor.verification.review.reviewer import (
    ReviewerFinding,
    ReviewFormatError,
    parse_recorded_review,
)
from orchestra.conductor.verification.review.tour_evidence import (
    TourEvidenceError,
    record_reviewed_tour,
)
from orchestra.conductor.verification.review.visual_evidence import (
    VisualEvidence,
    VisualEvidenceError,
    read_visual_evidence,
    record_reviewed_images,
    reviewed_images,
    visual_digest,
)
from orchestra.config.project_config import load_project_config
from orchestra.score.lookups import corrected_ids
from orchestra.score.planning.blueprint import (
    DemoSpec,
    TourSpec,
    blueprint_demonstrations,
    blueprint_tour,
)
from orchestra.stage.deliver import prompts
from orchestra.stage.deliver.context import JobFailed, Run, commit_tree, require
from orchestra.stage.deliver.evidence import STOP_REASON_PRIORITY, Blocker, StopReason, blocker_in
from orchestra.stage.deliver.guard import raise_unsafe
from orchestra.stage.deliver.progress import excerpt_text, json_object, json_strings
from orchestra.stage.deliver.routing import JobRoute
from orchestra.stage.deliver.tour import ensure_tour_evidence, reported_defects
from orchestra.stage.repair_sources import record_review_follow_up
from orchestra.tools.git import Git
from orchestra.tuner.catalog.select import SelectedCheck, select_checks
from orchestra.tuner.evidence.quarantine import QUARANTINE_TYPE
from orchestra.tuner.meta.runner import meta_runner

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


def _runs_at(
    run: Run, revision: str, records: Sequence[Record] | None = None
) -> dict[str, CheckRun]:
    """The latest phase-verify run of each check at a revision."""
    if records is None:
        records = run.ordered_records()
    corrected = corrected_ids(records, snapshot=False)
    found = [
        check_run
        for check_run in read_check_runs(records)
        if check_run.id not in corrected
        and check_run.phase == run.phase
        and check_run.trigger == TRIGGER
        and revision_matches(check_run.revision, revision)
    ]
    return {check_run.check_name: check_run for check_run in found}


def _unreproduced_failures(run: Run, head: str) -> frozenset[str]:
    """Checks whose recorded failure at `head` precedes a repair round that changed nothing."""
    records = run.ordered_records()
    order = {record["id"]: index for index, record in enumerate(records)}
    unchanged = [
        done
        for done in phase_repair_passes(records, run.phase)
        if done.outcome == "repaired" and done.base_revision == done.result_revision == head
    ]
    return frozenset(
        name
        for name, check_run in _runs_at(run, head, records).items()
        if check_run.result not in ("pass", "skip")
        and any(
            f"check:{name}" in done.failure_fingerprints
            and order[check_run.id] < order[done.record["id"]]
            for done in unchanged
        )
    )


def phase_verify_passed(run: Run, head: str, check: str) -> bool:
    result = _runs_at(run, head).get(check)
    return result is not None and result.result == "pass"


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


def _outside_diff_blocker(run: Run, head: str) -> str | None:
    """Stop before repair when a blocking check at head also fails at the merge base."""
    recorded = _runs_at(run, head)
    found = [
        recorded[item.check.id]
        for item in _blocking_checks(run)
        if item.check.id in recorded
        and recorded[item.check.id].result not in ("pass", "skip")
        and recorded[item.check.id].owner == "outside-the-diff"
    ]
    if not found:
        return None
    parts: list[str] = []
    for check_run in found:
        named = ", ".join(check_run.failing_node_ids) or "unrecorded nodes"
        revision = check_run.replay_revision or "unrecorded"
        parts.append(f"{check_run.check_name} {named} at merge-base {revision}")
    return "outside-the-diff: " + "; ".join(parts)


def _last_failed_checks(run: Run) -> frozenset[str]:
    """The checks that the last repair round had to fix."""
    passes = phase_repair_passes(run.project.records(), run.phase)
    if not passes:
        return frozenset()
    return frozenset(
        name.removeprefix("check:")
        for name in passes[-1].failure_fingerprints
        if name.startswith("check:")
    )


def _blocked(run: Run, head: str, only: Collection[str] | None = None) -> bool:
    """True when a blocking check failed at `head`; recorded results are not run again.

    A failure that a repair job left without a change runs once more.
    With `only`, a check outside it is not started, and only a failure is reported.
    """
    checks = _blocking_checks(run)
    rerun = _unreproduced_failures(run, head)
    recorded = {name: done for name, done in _runs_at(run, head).items() if name not in rerun}
    missing = [
        item.check.id
        for item in checks
        if item.check.id not in recorded and (only is None or item.check.id in only)
    ]
    recorded_fail = any(
        recorded[item.check.id].result not in ("pass", "skip")
        for item in checks
        if item.check.id in recorded
    )
    blocked = recorded_fail
    if missing:
        blocked = _run_levels(run, head, missing) or recorded_fail
    if only is not None and not blocked:
        return False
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
        for finding in parse_recorded_review(text)["findings"]
        if finding["severity"] == "judgment" and finding.get("blocking")
    )


def _reviewed_since(run: Run, head: str, check_id: str, *, response: bool) -> str | None:
    """The passing review that lets this one read only the later changes.

    Outside a response, a newer blueprint or a merge into the branch needs a full review.
    """
    records = run.ordered_records() if response else run.records_since_the_blueprint()
    corrected = corrected_ids(records, snapshot=False)
    git = Git(run.ready.place.worktree)
    for check_run in reversed(read_check_runs(records)):
        if (
            check_run.id not in corrected
            and check_run.phase == run.phase
            and check_run.trigger == TRIGGER
            and check_run.check_name == check_id
            and check_run.result == "pass"
            and (revision := git.resolve(check_run.revision)) not in (None, head)
            and git.is_ancestor(revision, head)
        ):
            merged = git.text("rev-list", "--merges", "--max-count=1", f"{revision}..{head}")
            return revision if response or not merged else None
    return None


def _visual_evidence(run: Run, head: str) -> VisualEvidence | None:
    """Read the capture at `head`; after a refusal, run the capture check once and read again.

    Return None when that capture run fails as a blocking check.
    """
    place = run.ready.place
    config = load_project_config(place.worktree)
    visual = config.review.visual
    if visual is None:
        raise JobFailed("review.visual is not configured")
    evidence: VisualEvidence | None = None
    # nosemgrep: orchestra.fail-loud-suppress -- the capture check runs, then the second read raises
    with suppress(VisualEvidenceError):
        evidence = read_visual_evidence(place.worktree, config, place.base, run.progress.directory)
    if evidence is not None:
        return evidence
    run.progress.event(f"review: no usable capture at {head[:12]}; running {visual.check}")
    if _run_levels(run, head, [visual.check]):
        return None
    try:
        return read_visual_evidence(place.worktree, config, place.base, run.progress.directory)
    except VisualEvidenceError as error:
        raise JobFailed(
            f"visual review: no usable capture at {head[:12]} after one {visual.check} run: {error}"
        ) from error


def _visual_applies(run: Run, head: str) -> bool:
    place = run.ready.place
    config = load_project_config(place.worktree)
    return visual_applies(place.worktree, config, base=place.base, phase_head=head)


def _demo_manifest(run: Run, head: str, spec: DemoSpec) -> tuple[DemoManifest, bool]:
    """Return the demonstrations at `head` and whether a review already covers them.

    A capture failure stops the run: a demo probe is not a repair-lane check.
    """
    place = run.ready.place
    log_dir = run.progress.directory
    try:
        reviewed = reviewed_demo(log_dir, head)
        existing = read_demo_media(log_dir, head) if reviewed is not None else None
        if (
            existing is not None
            and existing.digest == reviewed
            and existing.probe == spec.probe
            and {identifier for identifier, _ in spec.scenarios}
            <= {scenario.id for scenario in existing.scenarios}
        ):
            return existing, True
        run.progress.event(f"review: capturing demonstrations at {head[:12]}")
        manifest = capture_demo_evidence(
            place.worktree, base=place.base, log_dir=log_dir, spec=spec
        )
        return manifest, reviewed == manifest.digest
    except ValueError as error:
        raise JobFailed(f"demo review at {head[:12]}: {error}") from error


def _record_demo(log_dir: Path, head: str, digest: str | None) -> None:
    try:
        record_reviewed_demo(log_dir, head, digest)
    except DemoEvidenceError as error:
        raise JobFailed(f"demo review at {head[:12]}: {error}") from error


def _tour_manifest(run: Run, head: str, spec: TourSpec) -> tuple[TourManifest, bool]:
    """Return the tour at `head` and whether a review already covers it."""
    try:
        return ensure_tour_evidence(run, head, spec)
    except TourEvidenceError as error:
        raise JobFailed(f"tour review at {head[:12]}: {error}") from error


def _record_tour(log_dir: Path, head: str, digest: str | None) -> None:
    try:
        record_reviewed_tour(log_dir, head, digest)
    except TourEvidenceError as error:
        raise JobFailed(f"tour review at {head[:12]}: {error}") from error


def _review_route(run: Run, visual: VisualBrief | None) -> JobRoute:
    settings = load_project_config(run.ready.place.worktree).review.visual
    tag = settings.runner_tag if settings is not None else None
    if visual is None or tag is None:
        return run.role_route("review")
    route = run.role_route("review", frozenset({tag}))
    if not run.can_serve(route):
        raise JobFailed(
            f"visual review needs a runner with the tag {tag!r}, and no configured runner has it"
        )
    return route


def _review(
    run: Run, head: str, check_id: str, response: ResponseScope | None
) -> tuple[bool, str] | None:
    """Return whether the review passed, and the blocker when only a human can settle it.

    Return None when the visual capture check blocks, so the caller repairs first.
    """
    records = run.ordered_records() if response else run.records_since_the_blueprint()
    recorded = _runs_at(run, head, records).get(check_id)
    place = run.ready.place
    evidence: VisualEvidence | None = None
    log_dir = run.progress.directory
    if (recorded is None or recorded.result == "pass") and _visual_applies(run, head):
        evidence = _visual_evidence(run, head)
        if evidence is None:
            return None
        if recorded is not None and reviewed_images(log_dir, head) != visual_digest(evidence):
            run.progress.event("review: the recorded pass does not cover the current capture")
            recorded = None
    spec = blueprint_demonstrations(run.ready.blueprint.contract)
    manifest: DemoManifest | None = None
    if spec is not None and (recorded is None or recorded.result == "pass"):
        manifest, covered = _demo_manifest(run, head, spec)
        if recorded is not None and not covered:
            run.progress.event(
                "review: the recorded pass does not cover the current demonstrations"
            )
            recorded = None
    tour_spec = blueprint_tour(run.ready.blueprint.contract)
    tour: TourManifest | None = None
    if tour_spec is not None and (recorded is None or recorded.result == "pass"):
        tour, covered = _tour_manifest(run, head, tour_spec)
        if recorded is not None and not covered:
            run.progress.event("review: the recorded pass does not cover the current tour")
            recorded = None
    if recorded is None:
        since = _reviewed_since(run, head, check_id, response=response is not None)
        visual: VisualBrief | None = None
        digest: str | None = None
        if evidence is not None:
            evidence = stage_evidence(place.worktree, evidence)
            digest = visual_digest(evidence)
            visual = visual_brief(place.worktree, evidence)
        demo = (
            demo_brief(place.worktree, manifest, spec)
            if manifest is not None and spec is not None
            else None
        )
        tour_briefing: TourBrief | None = None
        if tour is not None and tour_spec is not None:
            stage_tour_evidence(place.worktree, log_dir, tour)
            tour_briefing = tour_brief(
                place.worktree,
                tour,
                tour_spec,
                reported_defects=reported_defects(log_dir, head),
            )
        brief = build_review_brief(
            run.project,
            place.worktree,
            base=place.base,
            phase_head=head,
            phase=run.phase,
            architecture_context=run.architecture_context,
            since=since,
            requested=response.requested if response else (),
            visual=visual,
            demo=demo,
            tour=tour_briefing,
        )
        prompt = prompts.review_prompt(brief)
        route = _review_route(run, visual)
        images = (
            *(visual.images if visual else ()),
            *(tour_briefing.images if tour_briefing else ()),
        )

        def judged_reply(sent: str) -> tuple[str, dict[str, ReviewerFinding]]:
            with run.job_group(f"review {run.phase}", [place.worktree]):
                result = run.job("review", run.phase, sent, place.worktree, route=route)
            require("review", run.phase, result)
            return judge_review(
                run.project,
                place.worktree,
                run.phase,
                head,
                result.final_text,
                since=since,
                delta_only=response is None,
                screens=visual.screens if visual else None,
                demos=demo.scenarios if demo else None,
                tours=tour_briefing.scenarios if tour_briefing else None,
                reported_defects=tour_briefing.defects if tour_briefing else (),
                images=images or None,
                opened_paths=result.opened_paths if (visual or tour_briefing) else None,
            )

        try:
            text, follow_ups = judged_reply(prompt)
        except ReviewFormatError as error:
            summary = f"review: invalid reply format, one new try: {error}"
            run.progress.event(summary)
            run.progress.structured_event(
                "VERIFY",
                summary,
                group="review",
                scope=run.phase,
                issue="invalid-reply",
                excerpt=excerpt_text(str(error)),
                fields=json_object(revision=head),
            )
            text, follow_ups = judged_reply(prompts.review_retry(prompt, str(error)))
        for subject, finding in follow_ups.items():
            record_review_follow_up(
                run.project, subject, finding, phase=run.phase, effort=run.ready.phase.effort
            )
            run.progress.event(
                f"review: late finding {finding['task']} ({finding['kind']}) is follow-up {subject}"
            )
        outcome = record_input_check(
            place.worktree,
            check_id=check_id,
            trigger=TRIGGER,
            revision=head,
            text=text,
            phase=run.phase,
            effort=run.ready.phase.effort,
            open_project=lambda: run.project,
        )
        passed = outcome.passed
        record_reviewed_images(log_dir, head, digest if passed else None)
        if manifest is not None:
            _record_demo(log_dir, head, manifest.digest if passed else None)
        if tour is not None:
            _record_tour(log_dir, head, tour.digest if passed else None)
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
        if source == "check" and name not in runs:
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
            review = source == "check" and name in runs and is_review_run(runs[name])
            blocks.append(f"## Output of {label}\n\n{body if review else body[-OUTPUT_LIMIT:]}")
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


def _repair_lanes(
    run: Run, current: _Round
) -> tuple[list[tuple[str, Blocker]], dict[str, tuple[str, ...]]]:
    """Return the blockers and the reply of each repair job by lane."""
    replies: dict[str, list[str]] = {lane.name: [] for lane in current.lanes}

    def reports() -> dict[str, tuple[str, ...]]:
        return {name: tuple(texts) for name, texts in replies.items()}

    def prompt_of(lane: StartedLane, extra: str = "") -> str:
        output = _failure_output(run, current.base_revision, lane.failure_fingerprints)
        brief = "\n\n".join(part for part in (lane.brief, output, extra) if part)
        return prompts.repair_prompt(lane.name, brief, Path(lane.write_root))

    def work(lane: StartedLane, prompt: str, root: Path) -> Blocker | None:
        name = f"r{current.number}-{lane.name}"
        done = run.job("repair", name, prompt, root, route=run.role_route("repair"))
        result = require("repair", name, done)
        replies[lane.name].append(result.final_text.strip())
        return blocker_in(result.final_text, lane.name)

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
    blockers = [
        (lane.name, blocker)
        for lane, blocker in zip(current.lanes, stopped, strict=True)
        if blocker
    ]
    if blockers:
        return blockers, reports()
    for lane in current.lanes:
        message = f"fix({run.phase}): repair round {current.number} {lane.name}"
        refusal = commit_tree(Path(lane.write_root), message)
        for _ in range(run.settings.fix_retries):
            if not refusal:
                break
            note = f"## The commit was refused\n\n{refusal}"
            with run.job_group(f"{group} {lane.name}", [Path(lane.write_root)]):
                blocker = work(lane, prompt_of(lane, note), Path(lane.write_root))
            if blocker:
                return [(lane.name, blocker)], reports()
            refusal = commit_tree(Path(lane.write_root), message)
        if refusal:
            raise JobFailed(f"repair {lane.name}: commit refused: {refusal}")
    return [], reports()


def _finish_round(run: Run, current: _Round) -> str | None:
    run.progress.update_run(stage="repair")
    blockers, reports = _repair_lanes(run, current)
    blocker = "; ".join(f"repair {lane}: {reported}" for lane, reported in blockers)
    job_blocked = bool(blockers)
    reasons = {reported.kind for _, reported in blockers}
    reason: StopReason = "repair-stalled"
    if reasons:
        reason = next(reason for reason in STOP_REASON_PRIORITY if reason in reasons)
    comment_round = all(
        name.startswith("finding:comment:")
        for lane in current.lanes
        for name in lane.failure_fingerprints
    )
    changed = [
        lane
        for lane in current.lanes
        if not job_blocked and Git(Path(lane.write_root)).head() != current.base_revision
    ]
    outcome = "contract-contradiction" if blocker else "repaired"
    if comment_round:
        if blocker:
            blocker = f"the repair job reported BLOCKED: {blocker}"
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
        integrate=not job_blocked,
        reports=reports,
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
        conflict = f"repair round {current.number}: lane {ended.conflict_lane} did not merge"
        if blocker:
            conflict = f"{conflict}; {blocker}"
        return _stop(run, conflict, reason if job_blocked else "unmerged")
    return _stop(run, blocker, reason) if blocker else None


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
        blocker = f"repair stopped ({started.breaker.outcome}): {started.breaker.reason}"
        return _stop(run, blocker, "repair-stalled")
    if not started.lanes:
        blocker = "a check or the review did not pass, and the store records no failure to repair"
        return _stop(run, blocker, "repair-no-input")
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


def contradiction_passes(records: Sequence[Record], phase: str) -> tuple[RepairPass, ...]:
    return tuple(
        done
        for done in phase_repair_passes(records, phase)
        if done.outcome == "contract-contradiction"
    )


def contradiction(run: Run) -> str | None:
    found = contradiction_passes(run.records_since_the_blueprint(), run.phase)
    return found[0].summary if found else None


def pending_repair_base(run: Run) -> str | None:
    pending = _pending_round(run)
    return pending.base_revision if pending else None


def resume_repair(run: Run) -> str | None:
    pending = _pending_round(run)
    return _finish_round(run, pending) if pending else None


def _stop(run: Run, blocker: str, reason: StopReason) -> str:
    run.progress.record_blocked("verify", run.phase, blocker, reason=reason)
    return blocker


def _prove_repairs(run: Run, head: str) -> bool:
    """Prove each open linked repair that a regression test covers; True when a proof failed."""
    if not run.ready.phase.repairs:
        return False
    place = run.ready.place
    try:
        proved = prove_repairs(
            run.project,
            run.ready.phase,
            place.worktree,
            place.base,
            head,
            meta_runner(load_project_config(place.worktree)),
        )
    except ValueError as error:
        raise JobFailed(str(error)) from error
    for item in proved:
        summary = (
            f"{TRIGGER}: proof of repair {item.repair} {'passed' if item.passed else 'failed'}"
        )
        if item.reason:
            summary += f" ({item.reason})"
        run.progress.event(summary)
        run.progress.structured_event(
            "VERIFY",
            summary,
            group="repair-proof",
            scope=run.phase,
            issue=None if item.passed else "proof-failed",
            fields=json_object(revision=head, repair=item.repair, passed=item.passed),
        )
    return any(not item.passed for item in proved)


def _record_surface(run: Run, head: str) -> None:
    """Run surface checks once at the passing head. Their failure does not block."""
    recorded = _runs_at(run, head)
    missing = [item.check.id for item in _surface_checks(run) if item.check.id not in recorded]
    if missing:
        _run_levels(run, head, missing)


def verify(run: Run, response: ResponseScope | None = None) -> str | None:
    """Return None when the review and phase-verify pass at HEAD, else the blocker."""
    run.progress.update_run(stage="verify")
    if blocker := resume_repair(run):
        return blocker
    if blocker := contradiction(run):
        return _stop(run, blocker, "contract-contradiction")
    while True:
        run.progress.update_run(stage="verify")
        head = Git(run.ready.place.worktree).head()
        if not _blocked(run, head, _last_failed_checks(run)) and not _prove_repairs(run, head):
            reviews = [item.check.id for item in _selected(run) if item.check.kind == "review"]
            results = [_review(run, head, check_id, response) for check_id in reviews]
            outcomes = [outcome for outcome in results if outcome is not None]
            if len(outcomes) == len(results):
                if judged := "; ".join(blocker for _, blocker in outcomes if blocker):
                    return _stop(run, judged, "review-blocking")
                if all(passed for passed, _ in outcomes) and not _blocked(run, head):
                    _record_surface(run, head)
                    return None
        if blocker := _outside_diff_blocker(run, head):
            return _stop(run, blocker, "base-failure")
        if blocker := repair(run, response):
            return blocker
