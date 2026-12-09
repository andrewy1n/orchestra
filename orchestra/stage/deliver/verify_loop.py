"""Run phase-verify, the review and the repair rounds until both pass."""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TypeGuard

from orchestra.canon.check_run import CheckRun, read_check_runs
from orchestra.canon.project_config import load_project_config
from orchestra.conductor.landing.repair_round import (
    StartedLane,
    end_repair_round,
    start_repair_round,
)
from orchestra.conductor.verification.evidence.revision import revision_matches
from orchestra.conductor.verification.levels import job, quarantine
from orchestra.conductor.verification.levels.calibration import phase_calibration
from orchestra.conductor.verification.levels.collect import collect_run
from orchestra.conductor.verification.levels.record_input import record_input_check
from orchestra.conductor.verification.repair_pass import phase_repair_passes
from orchestra.conductor.verification.review.review_brief import build_review_brief
from orchestra.conductor.verification.review.reviewer import parse_reviewer_output
from orchestra.score.lookups import direct_corrected_ids
from orchestra.stage.deliver import prompts
from orchestra.stage.deliver.context import Run, require
from orchestra.stage.deliver.evidence import blocker_in
from orchestra.stage.deliver.runner import JobFailed
from orchestra.tools.git import Git
from orchestra.tuner.catalog.select import SelectedCheck, select_checks
from orchestra.tuner.evidence.quarantine import QUARANTINE_TYPE

TRIGGER = "phase-verify"
_OUTPUT_LIMIT = 6000
_LEVELS_STATE = "levels.json"
_REPAIR_STATE = "repair.json"


@dataclass(frozen=True)
class _Round:
    number: int
    base_revision: str
    lanes: tuple[StartedLane, ...]


def _is_object(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict)


def _is_array(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _read_state(path: Path) -> dict[str, object] | None:
    if not path.is_file():
        return None
    value: object = json.loads(path.read_text(encoding="utf-8"))
    return value if _is_object(value) else None


def _selected(run: Run) -> tuple[SelectedCheck, ...]:
    tree = run.ready.place.worktree
    quarantined = quarantine.quarantined_from(tree, lambda: run.project.list(QUARANTINE_TYPE))
    return select_checks(load_project_config(tree), TRIGGER, quarantined)


def _runs_at(run: Run, revision: str) -> dict[str, CheckRun]:
    """The latest phase-verify run of each check at a revision."""
    records = run.project.records()
    corrected = direct_corrected_ids(records)
    found = [
        check_run
        for check_run in read_check_runs(records)
        if check_run.id not in corrected
        and check_run.phase == run.phase
        and check_run.trigger == TRIGGER
        and revision_matches(check_run.revision, revision)
    ]
    found.sort(key=lambda check_run: (check_run.recorded_at, check_run.write_order))
    return {check_run.check_name: check_run for check_run in found}


def _started_run(run: Run, head: str) -> str:
    tree = run.ready.place.worktree
    state_path = run.progress.directory / _LEVELS_STATE
    state = _read_state(state_path)
    if state is not None and state.get("revision") == head:
        run_id = str(state.get("run_id"))
        known = (tree / ".suite" / "levels" / run_id).is_dir()
        if known and job.poll(tree, run_id).get("reason") != "crashed":
            return run_id
    kind, domain = phase_calibration(run.project.records(), run.phase)
    run_id = job.start(tree, TRIGGER, head, run.ready.place.base, kind=kind, domain=domain)
    state_path.write_text(json.dumps({"run_id": run_id, "revision": head}), encoding="utf-8")
    return run_id


def _run_levels(run: Run, head: str) -> bool:
    tree = run.ready.place.worktree
    run_id = _started_run(run, head)
    run.progress.event(f"{TRIGGER}: running at {head[:12]}")
    state = job.poll(tree, run_id)
    while state["state"] == job.RUNNING:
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
    checks = [item for item in _selected(run) if item.check.kind != "review"]
    recorded = _runs_at(run, head)
    if all(item.check.id in recorded for item in checks):
        blocked = any(
            item.gate == "block" and recorded[item.check.id].result not in ("pass", "skip")
            for item in checks
        )
    else:
        blocked = _run_levels(run, head)
    run.progress.event(
        f"{TRIGGER}: {'blocking checks failed' if blocked else 'no blocking failure'}"
    )
    return blocked


def _judgments(text: str) -> str:
    return "; ".join(
        f"{finding.get('requirement') or finding['task']}: {finding['observed']}"
        for finding in parse_reviewer_output(text)["findings"]
        if finding["severity"] == "judgment" and finding.get("blocking")
    )


def _review(run: Run, head: str, check_id: str) -> tuple[bool, str]:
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
        )
        prompt = prompts.review_prompt(brief)
        result = require("review", run.phase, run.job("review", run.phase, prompt, place.worktree))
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
    run.progress.event(f"review: {'PASS' if passed else 'NEEDS_WORK'}")
    if passed:
        return True, ""
    judged = _judgments(text)
    return False, f"the review needs a human decision: {judged}" if judged else ""


def _failure_output(run: Run, revision: str, fingerprints: Sequence[str]) -> str:
    """What a repair job needs per failure; a command check records no output of its own."""
    runs = _runs_at(run, revision)
    checks = load_project_config(run.ready.place.worktree).checks
    findings = {record["subject"]: record for record in run.project.list("tuner:finding")}
    blocks: list[str] = []
    for fingerprint in fingerprints:
        source, _, name = fingerprint.partition(":")
        record = None
        if source == "check" and name in runs:
            record = runs[name].record
        elif source == "finding":
            record = findings.get(name)
        body = (record.get("body") or "").strip() if record is not None else ""
        if body:
            blocks.append(f"## Output of {fingerprint}\n\n{body[-_OUTPUT_LIMIT:]}")
        check = checks.get(name) if source == "check" else None
        if check is not None and check.command:
            blocks.append(
                f"## Command of {fingerprint}\n\n```\n{check.command}\n```\n\n"
                f"It failed{f' in `{check.cwd}`' if check.cwd else ''}. Run it to see why."
            )
    return "\n\n".join(blocks)


def _pending_round(run: Run) -> _Round | None:
    state = _read_state(run.progress.directory / _REPAIR_STATE)
    if state is None:
        return None
    number, base, lanes = state.get("number"), state.get("base_revision"), state.get("lanes")
    if not isinstance(number, int) or not isinstance(base, str) or not _is_array(lanes):
        raise JobFailed(f"{run.progress.directory / _REPAIR_STATE} is not a repair round")
    if any(done.round == number for done in phase_repair_passes(run.project.records(), run.phase)):
        (run.progress.directory / _REPAIR_STATE).unlink()
        return None
    return _Round(number, base, tuple(_lane(entry) for entry in lanes if _is_object(entry)))


def _texts(value: object) -> tuple[str, ...]:
    return tuple(str(item) for item in value) if _is_array(value) else ()


def _lane(entry: dict[str, object]) -> StartedLane:
    return StartedLane(
        name=str(entry["name"]),
        write_root=str(entry["write_root"]),
        branch=str(entry["branch"]),
        files=_texts(entry.get("files")),
        requirements=_texts(entry.get("requirements")),
        failure_fingerprints=_texts(entry.get("failure_fingerprints")),
        brief=str(entry["brief"]),
    )


def _commit(root: Path, message: str) -> str:
    """Commit a lane; return the refusal of git or a commit hook, else an empty string."""
    git = Git(root)
    if not git.text("status", "--porcelain", "--", ".", ":!.canon"):
        return ""
    git.text("add", "-A", "--", ".", ":!.canon")
    committed = git.run("commit", "-q", "-m", message)
    if committed.returncode != 0:
        return committed.stderr.strip() or committed.stdout.strip()
    return ""


def _repair_lanes(run: Run, current: _Round) -> str | None:
    def prompt_of(lane: StartedLane, extra: str = "") -> str:
        output = _failure_output(run, current.base_revision, lane.failure_fingerprints)
        brief = "\n\n".join(part for part in (lane.brief, output, extra) if part)
        return prompts.repair_prompt(lane.name, brief, Path(lane.write_root))

    def work(lane: StartedLane, prompt: str) -> str | None:
        name = f"r{current.number}-{lane.name}"
        result = require("repair", name, run.job("repair", name, prompt, Path(lane.write_root)))
        return blocker_in(result.final_text, lane.name) or None

    first = [prompt_of(lane) for lane in current.lanes]
    with ThreadPoolExecutor(max_workers=len(current.lanes)) as pool:
        stopped = list(pool.map(work, current.lanes, first))
    blockers: list[str] = []
    for lane, blocker in zip(current.lanes, stopped, strict=True):
        message = f"fix({run.phase}): repair round {current.number} {lane.name}"
        refusal = _commit(Path(lane.write_root), message)
        for _ in range(run.settings.fix_retries):
            if not refusal:
                break
            note = f"## The commit was refused\n\n{refusal}"
            blocker = work(lane, prompt_of(lane, note)) or blocker
            refusal = _commit(Path(lane.write_root), message)
        if refusal:
            raise JobFailed(f"repair {lane.name}: commit refused: {refusal}")
        if blocker:
            blockers.append(f"repair {lane.name}: {blocker}")
    return "; ".join(blockers) or None


def _finish_round(run: Run, current: _Round) -> str | None:
    blocker = _repair_lanes(run, current)
    changed = [
        lane for lane in current.lanes if Git(Path(lane.write_root)).head() != current.base_revision
    ]
    ended = end_repair_round(
        run.project,
        run.ready.place.repo,
        run.phase,
        round_number=current.number,
        base_revision=current.base_revision,
        lanes=[lane.name for lane in current.lanes],
        failure_fingerprints=[item for lane in current.lanes for item in lane.failure_fingerprints],
        addressed=[item for lane in changed for item in lane.failure_fingerprints],
        outcome="contract-contradiction" if blocker else "repaired",
    )
    (run.progress.directory / _REPAIR_STATE).unlink(missing_ok=True)
    run.progress.event(f"repair round {current.number}: {ended.outcome}")
    if ended.conflict_lane:
        return f"repair round {current.number}: lane {ended.conflict_lane} did not merge"
    return blocker


def _repair(run: Run) -> str | None:
    started = start_repair_round(
        run.project,
        run.ready.place.repo,
        run.phase,
        architecture_context=run.architecture_context,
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
    run.progress.event(f"repair round {current.number}: {len(current.lanes)} lane(s)")
    return _finish_round(run, current)


def verify(run: Run) -> str | None:
    """Return None when phase-verify and the review pass at HEAD, else the blocker."""
    if (pending := _pending_round(run)) and (blocker := _finish_round(run, pending)):
        return blocker
    while True:
        head = Git(run.ready.place.worktree).head()
        if not _blocked(run, head):
            reviews = [item.check.id for item in _selected(run) if item.check.kind == "review"]
            outcomes = [_review(run, head, check_id) for check_id in reviews]
            if all(passed for passed, _ in outcomes):
                return None
            if judged := "; ".join(blocker for _, blocker in outcomes if blocker):
                return judged
        if blocker := _repair(run):
            return blocker
