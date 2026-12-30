"""Run the waves until every work item is done and merged."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path

from orchestra.canon.fields import record_required_text
from orchestra.conductor.agents.base import is_array, is_object
from orchestra.conductor.landing.landing import task_branch
from orchestra.conductor.tasks import wave
from orchestra.conductor.tasks.close import task_close
from orchestra.conductor.tasks.task_checks import OUTSIDE_THE_DIFF
from orchestra.conductor.tasks.task_landing import land_and_close
from orchestra.config.project_config import CheckSpec, load_project_config
from orchestra.score.planning.work_item import WorkItem
from orchestra.stage.deliver import prompts
from orchestra.stage.deliver.context import (
    JobFailed,
    Run,
    commit_tree,
    failure_text,
    require,
)
from orchestra.stage.deliver.evidence import (
    STOP_REASON_PRIORITY,
    StopReason,
    blocker_in,
    has_unnamed_blocker,
    parse_blocker,
    task_evidence,
)
from orchestra.stage.deliver.guard import raise_unsafe
from orchestra.stage.deliver.progress import Progress, excerpt_text, json_object, json_strings
from orchestra.stage.deliver.routing import JobRoute, RoutedResult
from orchestra.tools.cli_tool import read_json
from orchestra.tools.git import Git

_INLINE = "inline"
_REFUSALS_BEFORE_MOVE = 2
_REFUSALS_LOG = "refusals.jsonl"
_REPORTED_BLOCKER = re.compile(r"^blocker: (.+)$", re.MULTILINE)


@dataclass(frozen=True)
class _Stop:
    text: str
    reason: StopReason


def _task_prompts(run: Run, items: Sequence[WorkItem]) -> dict[str, prompts.TaskPrompt]:
    records = run.project.records()
    found: dict[str, prompts.TaskPrompt] = {}
    for item in items:
        root = Path(item.write_root) if item.write_root else run.ready.place.worktree
        brief = run.render_brief(item.subject, records, root=root, project=run.project)
        found[item.subject] = prompts.TaskPrompt(item.subject, brief, root)
    return found


def _builder_checks(run: Run) -> list[CheckSpec]:
    config = load_project_config(run.ready.place.worktree)
    return [config.checks[check_id] for check_id in config.deliver.builder_checks]


def _batch_job(
    run: Run, route: JobRoute, tasks: Sequence[prompts.TaskPrompt]
) -> list[tuple[str, RoutedResult]]:
    first, *rest = tasks
    if rest:
        name = f"{first.task}+{len(rest)}"
        result = run.job(
            "batch",
            name,
            prompts.batch_prompt(tasks, _builder_checks(run)),
            first.write_root,
            [task.write_root for task in rest],
            route=route,
            members=[task.task for task in tasks],
        )
        if result.status == "ok" and has_unnamed_blocker(result.final_text):
            raise JobFailed(f"batch job {name} gave a BLOCKED line that names no task")
    else:
        return _single_job(run, route, first)
    return list(zip((task.task for task in tasks), _shares(result, len(tasks)), strict=True))


def _shares(result: RoutedResult, count: int) -> list[RoutedResult]:
    each, spare = divmod(result.tokens_total or 0, count)
    return [
        replace(
            result,
            tokens_total=None
            if result.tokens_total is None
            else each + (spare if not index else 0),
            cost_usd=None if result.cost_usd is None else result.cost_usd / count,
            duration_s=result.duration_s / count,
        )
        for index in range(count)
    ]


def _single_job(
    run: Run, route: JobRoute, task: prompts.TaskPrompt
) -> list[tuple[str, RoutedResult]]:
    prompt = prompts.build_prompt(task, _builder_checks(run))
    result = run.job("build", task.task, prompt, task.write_root, route=route)
    return [(task.task, result)]


def _build(
    run: Run, items: Sequence[WorkItem], tasks: dict[str, prompts.TaskPrompt]
) -> tuple[dict[str, RoutedResult], list[BaseException]]:
    batches: dict[JobRoute, list[prompts.TaskPrompt]] = {}
    singles: list[tuple[JobRoute, prompts.TaskPrompt]] = []
    for item in items:
        route, task = _try_route(run, item), tasks[item.subject]
        if item.assignee == _INLINE:
            batches.setdefault(route, []).append(task)
        else:
            singles.append((route, task))
    roots = [[task.write_root] for _, task in singles]
    roots += [[task.write_root for task in batch] for batch in batches.values()]
    group = f"build {', '.join(tasks)}"
    with run.parallel_group(group, roots) as places:
        jobs = [partial(_single_job, run, route, places.task(task)) for route, task in singles]
        jobs += [
            partial(_batch_job, run, route, [places.task(task) for task in batch])
            for route, batch in batches.items()
        ]
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            futures = [pool.submit(job) for job in jobs]
        raise_unsafe(futures)
    results: dict[str, RoutedResult] = {}
    raised: list[BaseException] = []
    for future in futures:
        if error := future.exception():
            raised.append(error)
            continue
        results.update((task, places.result(result)) for task, result in future.result())
    return results, raised


def _land_once(run: Run, item: WorkItem, result: RoutedResult) -> task_close.Closure:
    root = Path(item.write_root) if item.write_root else run.ready.place.worktree
    if refusal := commit_tree(root, f"feat({run.phase}): {item.subject}"):
        return task_close.Closure("in_progress", task_close.CODE_FAILED, (refusal,))
    evidence = task_evidence(item.subject, item.kind or "deliver", result)
    path = run.progress.file(f"evidence-{item.subject}.json", json.dumps(evidence))
    landing = land_and_close(run.project, run.ready.place.repo, item.subject, path)
    return landing.closure


def _refusals(run: Run, item: WorkItem) -> list[tuple[str, tuple[str, ...]]]:
    """The tier and tier moves of each refused job of this dispatch, from every run."""
    path = run.progress.directory / _REFUSALS_LOG
    if not path.is_file():
        return []
    found: list[tuple[str, tuple[str, ...]]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        entry = read_json(line)
        tier = entry.get("tier") if is_object(entry) else None
        moves = entry.get("moves") if is_object(entry) else None
        if not is_object(entry) or not isinstance(tier, str) or not is_array(moves):
            raise JobFailed(f"{path} is not valid; delete it to count refusals again")
        if entry.get("task") == item.subject and entry.get("dispatch") == item.dispatch_id:
            found.append((tier, tuple(str(move) for move in moves)))
    return found


def _record_refusal(run: Run, item: WorkItem, refused: RoutedResult) -> None:
    entry = {
        "task": item.subject,
        "dispatch": item.dispatch_id,
        "tier": refused.pick.tier,
        "moves": list(refused.pick.tier_moves),
    }
    with (run.progress.directory / _REFUSALS_LOG).open("a", encoding="utf-8") as log:
        log.write(json.dumps(entry) + "\n")


def _try_route(run: Run, item: WorkItem) -> JobRoute:
    """The route of the next try: one tier above the second refused job, once there is one."""
    route = run.task_route(item)
    refusals = _refusals(run, item)
    if len(refusals) < _REFUSALS_BEFORE_MOVE:
        return route
    tier, moves = refusals[_REFUSALS_BEFORE_MOVE - 1]
    if tier != route.tier and tier in run.router.settings.tier_order:
        route = replace(route, tier=tier, moves=moves)
    return run.moved_up(route, f"task land refused {item.subject} {_REFUSALS_BEFORE_MOVE} times")


def _land(run: Run, item: WorkItem, task: prompts.TaskPrompt, result: RoutedResult) -> _Stop | None:
    """Land one task, with fix jobs for refusals; return the blocker when it stays open."""
    retries = run.settings.fix_retries
    for attempt in range(retries + 1):
        closure = _land_once(run, item, result)
        code, reasons = closure.code, "; ".join(closure.reasons)
        if code == task_close.CODE_DONE:
            run.progress.event(f"{item.subject}: landed")
            return None
        stopped = blocker_in(result.final_text, item.subject)
        outside = closure.owner == OUTSIDE_THE_DIFF
        if code == task_close.CODE_FAILED and not stopped and not outside:
            _record_refusal(run, item, result)
        if outside:
            return _Stop(f"task {item.subject}: {reasons}", "base-failure")
        if stopped:
            return _Stop(f"task {item.subject}: {stopped}", stopped.kind)
        if code == task_close.CODE_PENDING_HUMAN:
            return _Stop(f"task {item.subject}: {reasons}", "needs-human")
        if attempt == retries:
            return _Stop(f"task {item.subject}: {reasons}", "task-refused")
        run.progress.event(f"{item.subject}: refused, fix {attempt + 1} of {retries}: {reasons}")
        run.progress.structured_event(
            "REFUSED",
            f"{item.subject}: refused, fix {attempt + 1} of {retries}: {reasons}",
            group="land",
            scope=item.subject,
            issue="refused",
            owner="code",
            excerpt=excerpt_text(reasons),
            fields=json_object(attempt=attempt + 1, retries=retries, reasons=reasons),
        )
        prompt = prompts.fix_prompt(task, (reasons,))
        with run.job_group(f"fix {item.subject}", [task.write_root]):
            route = _try_route(run, item)
            result = run.job("fix", item.subject, prompt, task.write_root, route=route)
        require("fix", item.subject, result)
    return None


def _run_wave(run: Run, items: Sequence[WorkItem]) -> _Stop | None:
    tasks = _task_prompts(run, items)
    results, raised = _build(run, items, tasks)
    blockers: list[_Stop] = []
    failed: list[str] = []
    landed = 0
    for item in items:
        if item.subject not in results:
            continue
        result = results[item.subject]
        if result.status != "ok":
            failed.append(f"{item.subject}: {failure_text(result)}")
            continue
        blocker = _land(run, item, tasks[item.subject], result)
        if blocker is None:
            landed += 1
        elif blocker.reason == "base-failure":
            return blocker
        else:
            blockers.append(blocker)
    run.progress.event(f"wave: {landed}/{len(items)} tasks landed")
    for error in raised:
        raise error
    if failed:
        raise JobFailed(f"build jobs failed: {'; '.join(failed)}")
    return _combine_stops(blockers)


def _combine_stops(stops: Sequence[_Stop]) -> _Stop | None:
    if not stops:
        return None
    reasons = {stop.reason for stop in stops}
    reason: StopReason = next(reason for reason in STOP_REASON_PRIORITY if reason in reasons)
    return _Stop("; ".join(stop.text for stop in stops), reason)


def _merging_task(run: Run) -> str | None:
    tree = Git(run.ready.place.worktree)
    head = tree.resolve("MERGE_HEAD")
    if head is None:
        return None
    for item in run.items():
        if tree.branch_tip(task_branch(run.phase, item.subject)) == head:
            return item.subject
    raise wave.WaveError(f"{run.ready.place.worktree} has a merge that no task started")


def _conflict_sides(run: Run, task: str, files: Sequence[str]) -> list[prompts.TaskPrompt]:
    git = Git(run.ready.place.worktree)
    sides: list[WorkItem] = []
    for item in run.items():
        branch = task_branch(run.phase, item.subject)
        if item.subject != task:
            if git.branch_tip(branch) is None or not git.is_ancestor(branch, "HEAD"):
                continue
            if not set(files) & set(git.changed_paths(run.ready.place.base, branch)):
                continue
        sides.append(item)
    return [_side(run, item) for item in sides]


def _side(run: Run, item: WorkItem) -> prompts.TaskPrompt:
    brief = f"# Brief: {item.subject}\n\n{item.record.get('body') or item.title}"
    return prompts.TaskPrompt(item.subject, brief, run.ready.place.worktree)


def resolve_conflict(
    progress: Progress,
    name: str,
    files: Sequence[str],
    tree: Path,
    prompt: str,
    run_job: Callable[[], RoutedResult],
) -> _Stop | None:
    progress.event(f"{name}: merge conflict in {', '.join(files)}")
    progress.structured_event(
        "MERGE",
        f"{name}: merge conflict in {', '.join(files)}",
        group="merge",
        scope=name,
        issue="conflict",
        excerpt=excerpt_text(", ".join(files)),
        fields=json_object(task=name, files=json_strings(files)),
    )
    result = run_job()
    require("resolve", name, result)
    if stopped := blocker_in(result.final_text, name):
        return _Stop(f"merge of {name}: {stopped}", stopped.kind)
    Git(tree).text("add", "-A", "--", *files)
    return None


def resolve_files(
    run: Run, name: str, files: Sequence[str], prompt: str, route: JobRoute
) -> _Stop | None:
    tree = run.ready.place.worktree

    def run_job() -> RoutedResult:
        with run.job_group(f"resolve {name}", [tree]):
            return run.job("resolve", name, prompt, tree, route=route)

    return resolve_conflict(run.progress, name, files, tree, prompt, run_job)


def _resolve(run: Run, task: str) -> _Stop | None:
    tree = run.ready.place.worktree
    git = Git(tree)
    files = git.unmerged_paths()
    if files:
        prompt = prompts.resolve_prompt(tree, task, files, _conflict_sides(run, task, files))
        merging = next((item for item in run.items() if item.subject == task), None)
        if merging is None:
            raise JobFailed(f"merge of {task}: the phase has no work item with that name")
        if stopped := resolve_files(run, task, files, prompt, run.task_route(merging)):
            git.text("merge", "--abort")
            return stopped
    outcome = wave.resolve(run.project, run.ready.place.repo, run.phase, task)
    if outcome.ready:
        run.progress.event(f"{task}: merge resolved")
        run.progress.structured_event(
            "MERGE",
            f"{task}: merge resolved",
            group="merge",
            scope=task,
            fields=json_object(task=task, resolved=True),
        )
        return None
    git.text("merge", "--abort")
    reason: StopReason = "base-failure" if outcome.owner == OUTSIDE_THE_DIFF else "merge-refused"
    return _Stop(f"merge of {task}: {'; '.join(outcome.refusals)}", reason)


def _merge(run: Run) -> _Stop | None:
    conflict = _merging_task(run)
    while True:
        if conflict is not None and (blocker := _resolve(run, conflict)):
            return blocker
        end = wave.end(run.project, run.ready.place.repo, run.phase)
        if end.merged:
            run.progress.event(f"merged {', '.join(end.merged)}")
            run.progress.structured_event(
                "MERGE",
                f"merged {', '.join(end.merged)}",
                group="merge",
                scope=run.phase,
                fields=json_object(merged=json_strings(end.merged)),
            )
        if end.conflict:
            conflict = end.conflict
            continue
        done = {item.subject for item in run.items() if item.lifecycle_state == "done"}
        stuck = [f"{task} ({why})" for task, why in end.skipped if task in done]
        return _Stop(f"done tasks did not merge: {', '.join(stuck)}", "unmerged") if stuck else None


def _recorded_blocker(run: Run, items: Sequence[WorkItem]) -> _Stop | None:
    """A task a job gave up on stays blocked until `plan` writes a newer blueprint."""
    open_tasks = {item.subject for item in items if item.lifecycle_state == "in_progress"}
    reports = {
        record["subject"]: record
        for record in run.records_since_the_blueprint()
        if record["record_type"] == "conductor:execution-report" and record["subject"] in open_tasks
    }
    blockers: list[_Stop] = []
    for task, record in sorted(reports.items()):
        if record_required_text(record, "result") == "blocked" and (
            found := _REPORTED_BLOCKER.search(record.get("body") or "")
        ):
            blocker = parse_blocker(found.group(1), stored=True)
            blockers.append(_Stop(f"task {task}: {blocker}", blocker.kind))
    return _combine_stops(blockers)


def _stop(run: Run, blocker: _Stop) -> str:
    run.progress.record_blocked("build", run.phase, blocker.text, reason=blocker.reason)
    return blocker.text


def build(run: Run) -> str | None:
    """Return None when every task is done and merged, else the blocker."""
    run.progress.update_run(stage="build")
    if blocker := _merge(run):
        return _stop(run, blocker)
    while True:
        items = run.items()
        if all(item.lifecycle_state == "done" for item in items):
            return None
        if blocker := _recorded_blocker(run, items):
            return _stop(run, blocker)
        active = [item for item in items if item.lifecycle_state == "in_progress"]
        if not active:
            started = wave.start(run.project, run.ready.place.repo, run.phase)
            names = {task.task for task in started.tasks}
            task_names = sorted(names)
            run.progress.event(f"wave {started.wave}: started {', '.join(task_names)}")
            stats = json_object(tasks=len(task_names))
            if isinstance(started.wave, int):
                stats["wave"] = started.wave
            run.progress.structured_event(
                "WAVE",
                f"wave {started.wave}: started {', '.join(task_names)}",
                group=f"wave-{started.wave}",
                scope=run.phase,
                stats=stats,
                fields=json_object(tasks=json_strings(task_names)),
            )
            active = [item for item in run.items() if item.subject in names]
        blocker = _run_wave(run, active)
        if blocker is not None and blocker.reason == "base-failure":
            return _stop(run, blocker)
        merge_blocker = _merge(run)
        found = _combine_stops([stop for stop in (blocker, merge_blocker) if stop])
        if found:
            return _stop(run, found)
