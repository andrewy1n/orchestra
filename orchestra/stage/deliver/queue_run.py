"""Run queued items in order in the current process."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Condition, Thread
from typing import Literal, TextIO

from orchestra.canon.errors import StoreError
from orchestra.canon.job import refuse_job_write
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.workspace import StoreNotReady, Workspace
from orchestra.conductor.agents.ledger import Clock
from orchestra.conductor.cli.wave_commands import BriefRenderer
from orchestra.conductor.landing.github_pr import github_client
from orchestra.conductor.landing.landing import (
    LandingPlaceError,
    is_milestone_branch,
    latest_pull_request,
    phase_place,
)
from orchestra.conductor.verification.review.repair_brief import ArchitectureContext
from orchestra.config.project_config import MAX_PARALLEL as MAX_PARALLEL
from orchestra.config.project_config import ProjectConfigError
from orchestra.config.resolve import resolve_worktree
from orchestra.score.planning.phase import current_phase_model
from orchestra.score.planning.phase_touches import phase_patterns
from orchestra.stage import deliver
from orchestra.stage.deliver import (
    job,
    milestone,
    milestone_job,
    preflight,
    queue_claims,
    queue_report,
    queue_store,
)
from orchestra.stage.deliver.finish import ClientFor
from orchestra.stage.deliver.milestone_schedule import (
    Places,
    environment_failure_signature,
    parallel_limit,
)
from orchestra.stage.deliver.routing import (
    NO_FLAGS,
    AdapterFor,
    RunnerFlags,
    Sleep,
    configured_adapter,
)

_CANCEL_JOIN_SECONDS = 30
_SHARED_STOPS = {"store-failure", "no-quota", "post-merge-failed", "environment-failure"}
_EXIT_CODES = {
    "complete": 0,
    "stop-time": 0,
    "store-failure": 2,
    "cancelled": 2,
    "crash-limit": 2,
    "report-failed": 2,
}


@dataclass(frozen=True)
class Runner:
    workspace: Workspace
    repo: Path
    cwd: Path
    stream: TextIO
    render_brief: BriefRenderer
    architecture_context: ArchitectureContext
    flags: RunnerFlags = NO_FLAGS
    adapter_for: AdapterFor = configured_adapter
    client_for: ClientFor = github_client
    clock: Clock = time.time
    sleep: Sleep = time.sleep
    places: Places | None = None
    claims: queue_claims.Claims | None = None

    def item(
        self,
        root: Path,
        kind: str,
        slug: str,
        may_start: Callable[[], bool],
        gate: milestone.PhaseGate = milestone.NO_GATE,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> milestone.MilestoneResult:
        if kind == "milestone":
            try:
                result, _ = milestone_job.run_foreground(
                    self.repo,
                    slug,
                    lambda: milestone.run(
                        self.workspace,
                        self.repo,
                        slug,
                        cwd=self.cwd,
                        stream=self.stream,
                        render_brief=self.render_brief,
                        architecture_context=self.architecture_context,
                        flags=self.flags,
                        adapter_for=self.adapter_for,
                        client_for=self.client_for,
                        clock=self.clock,
                        sleep=self.sleep,
                        may_start_phase=may_start,
                        gate=gate,
                        cancelled=cancelled,
                        parallel=self.places.limit if self.places is not None else 1,
                        places=self.places,
                        claims=self.claims,
                        handle_interrupt=False,
                    ),
                )
            except job.ActiveDeliver as error:
                return milestone.MilestoneResult("stopped", "milestone-active", slug, str(error))
            return result
        directory = root / "phases" / slug
        directory.mkdir(parents=True, exist_ok=True)
        milestone.reset_attempts(directory)
        steps = milestone.Steps(directory, self.stream, cancelled)
        try:
            records = steps.call("post-merge check", slug, self.checked_records)
            phase = current_phase_model(slug, records)
            if phase is None or phase.milestone is not None:
                raise milestone.Stopped("phase-failed", slug, "The standalone phase is missing.")
            try:
                place = phase_place(phase, self.repo)
            except LandingPlaceError as error:
                raise milestone.Stopped("phase-failed", slug, str(error)) from error
            if is_milestone_branch(place.base.removeprefix("refs/heads/")):
                raise milestone.Stopped(
                    "phase-failed", slug, "The phase targets a milestone branch."
                )
            if phase.record["lifecycle_state"] != "done":
                steps.call(
                    "plan",
                    slug,
                    partial(
                        milestone.plan,
                        self.workspace,
                        self.repo,
                        phase,
                        stream=self.stream,
                        flags=self.flags,
                        adapter_for=self.adapter_for,
                        clock=self.clock,
                        sleep=self.sleep,
                    ),
                )
                if gate is not milestone.NO_GATE:
                    steps.call("claim", slug, partial(gate.hold, slug))
                steps.call(
                    "start phase",
                    slug,
                    lambda: milestone.check_deadline(
                        self.repo, phase, self.checked_records(), may_start
                    ),
                )
            return steps.call("deliver", slug, partial(self.deliver_phase, slug))
        except milestone.Stopped as stop:
            return stop.result
        finally:
            gate.release()

    def checked_records(self) -> list[Record]:
        records = self.workspace.open().records()
        milestone.post_merge_check(records)
        return records

    def deliver_phase(self, slug: str) -> milestone.MilestoneResult:
        try:
            result = deliver.deliver(
                self.workspace,
                self.repo,
                slug,
                cwd=self.cwd,
                stream=self.stream,
                render_brief=self.render_brief,
                architecture_context=self.architecture_context,
                flags=self.flags,
                adapter_for=self.adapter_for,
                client_for=self.client_for,
                clock=self.clock,
                sleep=self.sleep,
                auto_merge=False,
                update_ready=True,
            )
        except (preflight.Refused, ProjectConfigError) as error:
            raise milestone.Stopped("phase-failed", slug, str(error)) from error
        if result.blocked or not result.url:
            raise milestone.Stopped("phase-failed", slug, result.blocker or result.url)
        return milestone.MilestoneResult(
            "merged" if result.merge_commit else "ready",
            phase=slug,
            url=result.url,
        )

    def outcome(
        self,
        result: milestone.MilestoneResult,
        run_id: str,
        started: float,
    ) -> JsonObject:
        fields: JsonObject = {
            "outcome": result.result,
            "reason": result.reason,
            "phase": result.phase,
            "detail": result.detail,
            "url": result.url,
            "run_id": run_id,
            "started_at": started,
            "ended_at": self.clock(),
        }
        if (
            result.result == "stopped"
            and result.phase
            and result.reason not in {"store-failure", "queue-stopped"}
        ):
            records = self.workspace.open().records()
            pull = latest_pull_request(records, result.phase)
            if pull is not None:
                fields["url"] = pull.url
            signature = environment_failure_signature(self.workspace, self.repo, result, started)
            if signature is not None:
                fields["failure_signature"] = signature
        return fields


def _interrupt(item: JsonObject, run_id: str, reason: str) -> None:
    item["status"] = "pending"
    item["note"] = f"Run {run_id} stopped with {reason}."


def recover(root: Path, run_id: str, now: float) -> bool:
    recovered = False
    with queue_store.edit(root) as entries:
        for item in entries:
            if item["status"] != "running":
                continue
            crashes = item["crashes"]
            assert type(crashes) is int
            item["crashes"] = crashes + 1
            previous = item.get("result")
            previous_run = previous.get("run_id") if isinstance(previous, dict) else None
            if crashes + 1 < 2:
                item["result"] = _interrupted_outcome(
                    item,
                    previous_run if isinstance(previous_run, str) else run_id,
                    now,
                    "worker-crashed",
                    "The worker died during this item.",
                )
                _interrupt(item, run_id, "worker-crashed")
                continue
            item["status"] = "stopped"
            item.pop("note", None)
            item["result"] = {
                "outcome": "stopped",
                "reason": "crash-limit",
                "phase": item["slug"],
                "detail": "The worker died twice during this item.",
                "url": "",
                "run_id": run_id,
                "ended_at": now,
                "started_at": previous.get("started_at")
                if isinstance(previous, dict) and previous_run == run_id
                else None,
            }
            recovered = True
    return recovered


def _next(
    root: Path,
    run_id: str,
    until: float,
    clock: Clock,
) -> tuple[JsonObject, float] | Literal["stop-time"] | None:
    with queue_store.edit(root) as entries:
        now = clock()
        if now >= until:
            return "stop-time"
        for item in entries:
            if item["status"] == "pending":
                item["status"] = "running"
                item.pop("note", None)
                previous = item.get("result")
                if isinstance(previous, dict) and previous.get("run_id") == run_id:
                    attempts = item.get("attempts")
                    item["attempts"] = (
                        [*attempts, previous] if isinstance(attempts, list) else [previous]
                    )
                else:
                    item.pop("attempts", None)
                item["result"] = {"run_id": run_id, "started_at": now}
                return item, now
    return None


def reset_restarts(root: Path) -> None:
    job.write_json(
        root / "state.json",
        {
            "restarts": 0,
            "completion": queue_store.state(root).finished,
        },
    )


def _finish(root: Path, item: JsonObject, outcome: JsonObject, run_id: str) -> str:
    reason = str(outcome["reason"])
    with queue_store.transaction(root) as state:
        current = next(
            entry for entry in state.items if queue_store.key(entry) == queue_store.key(item)
        )
        signature = outcome.get("failure_signature")
        if signature is not None:
            previous = state.environment.get("signatures")
            signatures = (
                previous
                if state.environment.get("run_id") == run_id and isinstance(previous, list)
                else []
            )
            if signature in signatures:
                reason = "environment-failure"
            else:
                state.environment = {"run_id": run_id, "signatures": [*signatures, signature]}
        current["result"] = outcome
        if reason == "queue-stopped":
            outcome["outcome"] = "interrupted"
            _interrupt(current, run_id, reason)
            return ""
        if reason in _SHARED_STOPS or reason == "stop-time":
            _interrupt(current, run_id, reason)
            return reason
        current["status"] = "done" if outcome["outcome"] in ("ready", "merged") else "stopped"
    reset_restarts(root)
    return ""


def finalize(
    root: Path,
    run_dir: Path,
    until: float,
    end: float,
    reason: str,
    detail: str,
    *,
    parallel: int = 1,
) -> JsonObject:
    response: JsonObject = {
        "run_id": run_dir.name,
        "until": until,
        "ended_at": end,
        "reason": reason,
        "detail": detail,
        "exit_code": _EXIT_CODES.get(reason, 1),
        "report": str(run_dir / "report.md"),
        "report_json": str(run_dir / "report.json"),
    }
    try:
        queue_report.write(
            run_dir, queue_store.items(root), until, end, reason, detail, parallel=parallel
        )
    except (OSError, ValueError) as error:
        response.update({"exit_code": 2, "report_error": str(error)})
    job.write_json(run_dir / "result.json", response)
    return response


def _item_thread(
    runner: Runner,
    root: Path,
    run_id: str,
    item: JsonObject,
    started: float,
    may_start: Callable[[], bool],
    claims: queue_claims.Claims,
    results: SimpleQueue[tuple[tuple[str, str], JsonObject | BaseException]],
    condition: Condition,
) -> None:
    key = queue_store.key(item)

    def report(payload: JsonObject | BaseException) -> None:
        results.put((key, payload))
        with condition:
            condition.notify_all()

    def check_stop() -> None:
        if claims.stopped.is_set():
            raise milestone.Stopped("queue-stopped", key[1], "The queue stopped.")

    def sleep(seconds: float) -> None:
        check_stop()
        if runner.sleep is time.sleep:
            claims.stopped.wait(seconds)
        else:
            runner.sleep(seconds)
        check_stop()

    try:
        check_stop()
        local = replace(runner, sleep=sleep)
        kind, slug = key
        directory = (
            milestone.directory(local.repo, slug) if kind == "milestone" else root / "phases" / slug
        )
        gate = queue_claims.Gate(
            claims,
            lambda phase: phase_patterns(phase, local.workspace.open().records()),
            milestone.Steps(directory, local.stream).event,
        )
        result = local.item(root, kind, slug, may_start, gate, claims.stopped.is_set)
        outcome = local.outcome(result, run_id, started)
    except BaseException as error:  # noqa: BLE001 -- handed to the main thread, which raises it
        report(error)
    else:
        report(outcome)


def _interrupted_outcome(
    item: JsonObject, run_id: str, ended: float, reason: str, detail: str
) -> JsonObject:
    previous = item.get("result")
    return {
        "outcome": "interrupted",
        "reason": reason,
        "phase": "",
        "url": "",
        "detail": detail,
        "run_id": run_id,
        "ended_at": ended,
        "started_at": previous.get("started_at") if isinstance(previous, dict) else None,
    }


@dataclass(frozen=True)
class Running:
    item: JsonObject
    thread: Thread
    holds_place: bool = False


def _parallel_loop(
    root: Path,
    run_dir: Path,
    until: float,
    runner: Runner,
    limit: int,
    may_start: Callable[[], bool],
    claims: queue_claims.Claims,
    places: Places,
    active: dict[tuple[str, str], Running],
) -> tuple[str, str]:
    results: SimpleQueue[tuple[tuple[str, str], JsonObject | BaseException]] = SimpleQueue()
    condition = places.condition
    timeout = resolve_worktree(runner.repo, runner.repo).shutdown_timeout_s
    opened = runner.workspace.opened
    workspace = (
        replace(runner.workspace, store=opened.store_path, opened=None)
        if opened is not None
        else runner.workspace
    )
    worker = replace(runner, workspace=workspace, places=places, claims=claims)
    reason = detail = ""
    failure: BaseException | None = None
    stop_deadline: float | None = None
    serial = False
    waiting_for: str | None = None
    run_id = run_dir.name
    while True:
        if not reason and failure is None and results.empty():
            pending = [item for item in queue_store.items(root) if item["status"] == "pending"]
            if not active:
                serial = any(
                    type(item["crashes"]) is int and item["crashes"] > 0 for item in pending
                )
            waiting_for = None
            if pending:
                kind, _ = queue_store.key(pending[0])
                effective_limit = 1 if serial else limit
                can_start = len(active) < effective_limit
                if can_start and kind == "phase":
                    can_start = places.active < places.limit
                if can_start:
                    reserved = False
                    if kind == "phase":
                        reserved = places.try_acquire()
                        can_start = reserved
                    if can_start:
                        selected = _next(root, run_id, until, runner.clock)
                        if selected == "stop-time":
                            if reserved:
                                places.release()
                            reason, detail = "stop-time", "The queue stop time passed."
                        elif selected is not None:
                            item, started = selected
                            thread = Thread(
                                target=_item_thread,
                                args=(
                                    worker,
                                    root,
                                    run_id,
                                    item,
                                    started,
                                    may_start,
                                    claims,
                                    results,
                                    condition,
                                ),
                                daemon=True,
                            )
                            active[queue_store.key(item)] = Running(item, thread, reserved)
                            thread.start()
                            continue
                        elif reserved:
                            places.release()
                    else:
                        waiting_for = kind
                else:
                    waiting_for = kind
        if not active:
            break
        wait = None if stop_deadline is None else max(0.0, stop_deadline - time.monotonic())

        def can_wake(
            reason: str = reason,
            failure: BaseException | None = failure,
            waiting_for: str | None = waiting_for,
            serial: bool = serial,
        ) -> bool:
            if not results.empty():
                return True
            if reason or failure is not None or waiting_for is None:
                return False
            effective_limit = 1 if serial else limit
            if len(active) >= effective_limit:
                return False
            if waiting_for == "phase":
                return places.active < places.limit
            return True

        with condition:
            if not can_wake():
                if wait is None:
                    condition.wait_for(can_wake)
                else:
                    condition.wait_for(can_wake, timeout=wait)
        try:
            key, outcome = results.get_nowait()
        except Empty:
            if stop_deadline is not None and time.monotonic() >= stop_deadline:
                break
            continue
        running = active.pop(key)
        if running.holds_place:
            places.release()
        item = running.item
        if isinstance(outcome, BaseException):
            if failure is None:
                failure = outcome
            else:
                failure.add_note(f"Queue item {key[0]} {key[1]} also failed: {outcome!r}")
            if stop_deadline is None:
                claims.stop()
                stop_deadline = time.monotonic() + timeout
            continue
        stopped = _finish(root, item, outcome, run_id)
        if stopped in _SHARED_STOPS and stop_deadline is None:
            reason, detail = stopped, str(outcome["detail"])
            claims.stop()
            stop_deadline = time.monotonic() + timeout
        elif stopped and not reason:
            reason, detail = stopped, str(outcome["detail"])
        queue_report.write(
            run_dir, queue_store.items(root), until, None, reason, detail, parallel=limit
        )
    if failure is not None:
        raise failure
    return reason or "complete", detail


def run(
    root: Path,
    run_dir: Path,
    until: float,
    runner: Runner,
    *,
    parallel: int = 1,
    on_start: Callable[[], object] = lambda: None,
    on_stop: Callable[[], object] = lambda: None,
) -> JsonObject:
    parallel_limit(parallel)
    condition = Condition()
    claims = queue_claims.Claims(condition)
    places = Places(parallel, condition) if parallel > 1 else None
    active: dict[tuple[str, str], Running] = {}
    clock = runner.clock

    def may_start() -> bool:
        return clock() < until

    def loop() -> tuple[str, str]:
        if recover(root, run_dir.name, runner.clock()):
            reset_restarts(root)
            queue_report.write(
                run_dir, queue_store.items(root), until, None, "", "", parallel=parallel
            )
        refuse_job_write(runner.workspace.open().store_path)
        if parallel > 1:
            assert places is not None
            runner.checked_records()
            return _parallel_loop(
                root, run_dir, until, runner, parallel, may_start, claims, places, active
            )
        while True:
            if not any(item["status"] == "pending" for item in queue_store.items(root)):
                return "complete", ""
            if not may_start():
                return "stop-time", "The queue stop time passed."
            runner.checked_records()
            selected = _next(root, run_dir.name, until, runner.clock)
            if selected == "stop-time":
                return "stop-time", "The queue stop time passed."
            if selected is None:
                return "complete", ""
            item, started = selected
            result = runner.item(root, *queue_store.key(item), may_start)
            outcome = runner.outcome(result, run_dir.name, started)
            reason = _finish(root, item, outcome, run_dir.name)
            if reason:
                return reason, result.detail
            queue_report.write(
                run_dir, queue_store.items(root), until, None, "", "", parallel=parallel
            )

    try:
        on_start()
        reason, detail = loop()
        on_stop()
    except milestone.Stopped as stop:
        reason, detail = stop.result.reason, stop.result.detail
    except (StoreError, StoreNotReady) as error:
        reason, detail = "store-failure", str(error)
    except KeyboardInterrupt:
        claims.stop()
        reason, detail = "cancelled", "The worker received a cancel signal."
    except OSError as error:
        reason, detail = "report-failed", str(error)
    finally:
        if active and not claims.stopped.is_set():
            claims.stop()
    on_stop()
    if reason == "cancelled":
        deadline = time.monotonic() + _CANCEL_JOIN_SECONDS
        for running in active.values():
            if running.thread.is_alive():
                running.thread.join(max(0.0, deadline - time.monotonic()))
    if reason in _SHARED_STOPS | {"cancelled", "report-failed", "stop-time"} or active:
        with queue_store.edit(root) as entries:
            for item in entries:
                if item["status"] == "running":
                    item_reason = (
                        "queue-stopped"
                        if reason in _SHARED_STOPS and queue_store.key(item) in active
                        else reason
                    )
                    item["result"] = _interrupted_outcome(
                        item, run_dir.name, runner.clock(), item_reason, detail
                    )
                    _interrupt(item, run_dir.name, item_reason)
    return finalize(root, run_dir, until, runner.clock(), reason, detail, parallel=parallel)
