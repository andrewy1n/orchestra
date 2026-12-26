"""Run queued items in order in the current process."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import TextIO

from orchestra.canon.errors import StoreError
from orchestra.canon.job import refuse_job_write
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.workspace import StoreNotReady, Workspace
from orchestra.conductor.agents.ledger import Clock
from orchestra.conductor.agents.telemetry import read_events
from orchestra.conductor.cli.wave_commands import BriefRenderer
from orchestra.conductor.landing.github_pr import github_client
from orchestra.conductor.landing.landing import (
    LandingPlaceError,
    is_milestone_branch,
    latest_pull_request,
    phase_place,
)
from orchestra.conductor.verification.review.repair_brief import ArchitectureContext
from orchestra.score.planning.phase import current_phase_model
from orchestra.stage import deliver
from orchestra.stage.deliver import (
    job,
    milestone,
    milestone_job,
    preflight,
    queue_report,
    queue_store,
)
from orchestra.stage.deliver.finish import ClientFor
from orchestra.stage.deliver.routing import (
    NO_FLAGS,
    AdapterFor,
    RunnerFlags,
    Sleep,
    configured_adapter,
)

_SHARED_STOPS = {"stop-time", "store-failure", "no-quota", "post-merge-failed"}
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

    def item(
        self, root: Path, kind: str, slug: str, may_start: Callable[[], bool]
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
                    ),
                )
            except job.ActiveDeliver as error:
                return milestone.MilestoneResult("stopped", "milestone-active", slug, str(error))
            return result
        directory = root / "phases" / slug
        directory.mkdir(parents=True, exist_ok=True)
        milestone.reset_attempts(directory)
        steps = milestone.Steps(directory, self.stream)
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
            )
        except preflight.Refused as error:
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
        if result.result == "stopped" and result.phase and result.reason != "store-failure":
            records = self.workspace.open().records()
            pull = latest_pull_request(records, result.phase)
            if pull is not None:
                fields["url"] = pull.url
            phase = current_phase_model(result.phase, records)
            if result.reason == "phase-failed" and phase is not None:
                try:
                    place = phase_place(phase, self.repo)
                except LandingPlaceError:
                    return fields
                blocked = next(
                    (
                        event
                        for event in reversed(read_events(place.repo, result.phase))
                        if event.kind == "BLOCKED"
                    ),
                    None,
                )
                if (
                    blocked is not None
                    and blocked.owner == "environment"
                    and datetime.fromisoformat(blocked.at).timestamp() >= started
                ):
                    fields["failure_signature"] = [blocked.fields.get("reason"), blocked.summary]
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
            if crashes + 1 < 2:
                _interrupt(item, run_id, "worker-crashed")
                continue
            item["status"] = "stopped"
            item.pop("note", None)
            previous = item.get("result")
            item["result"] = {
                "outcome": "stopped",
                "reason": "crash-limit",
                "phase": item["slug"],
                "detail": "The worker died twice during this item.",
                "url": "",
                "run_id": run_id,
                "ended_at": now,
                "started_at": previous.get("started_at") if isinstance(previous, dict) else now,
            }
            recovered = True
    return recovered


def _next(
    root: Path,
    run_id: str,
    until: float,
    clock: Clock,
) -> tuple[JsonObject, float] | None:
    with queue_store.edit(root) as entries:
        now = clock()
        if now >= until:
            raise milestone.Stopped("stop-time", "", "The queue stop time passed.")
        for item in entries:
            if item["status"] == "pending":
                item["status"] = "running"
                item.pop("note", None)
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
        if reason in _SHARED_STOPS or reason == "environment-failure":
            _interrupt(current, run_id, reason)
            return reason
        current["status"] = "done" if outcome["outcome"] in ("ready", "merged") else "stopped"
    reset_restarts(root)
    return ""


def finalize(
    root: Path, run_dir: Path, until: float, end: float, reason: str, detail: str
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
        queue_report.write(run_dir, queue_store.items(root), until, end, reason, detail)
    except (OSError, ValueError) as error:
        response.update({"exit_code": 2, "report_error": str(error)})
    job.write_json(run_dir / "result.json", response)
    return response


def run(
    root: Path,
    run_dir: Path,
    until: float,
    runner: Runner,
    *,
    on_start: Callable[[], object] = lambda: None,
    on_stop: Callable[[], object] = lambda: None,
) -> JsonObject:
    def may_start() -> bool:
        return runner.clock() < until

    def loop() -> tuple[str, str]:
        if recover(root, run_dir.name, runner.clock()):
            reset_restarts(root)
            queue_report.write(run_dir, queue_store.items(root), until, None, "", "")
        refuse_job_write(runner.workspace.open().store_path)
        while True:
            if not any(item["status"] == "pending" for item in queue_store.items(root)):
                return "complete", ""
            if not may_start():
                return "stop-time", "The queue stop time passed."
            runner.checked_records()
            selected = _next(root, run_dir.name, until, runner.clock)
            if selected is None:
                return "complete", ""
            item, started = selected
            result = runner.item(root, *queue_store.key(item), may_start)
            outcome = runner.outcome(result, run_dir.name, started)
            reason = _finish(root, item, outcome, run_dir.name)
            if reason:
                return reason, result.detail
            queue_report.write(run_dir, queue_store.items(root), until, None, "", "")

    try:
        on_start()
        reason, detail = loop()
        on_stop()
    except milestone.Stopped as stop:
        reason, detail = stop.result.reason, stop.result.detail
    except (StoreError, StoreNotReady) as error:
        reason, detail = "store-failure", str(error)
    except KeyboardInterrupt:
        reason, detail = "cancelled", "The worker received a cancel signal."
    except OSError as error:
        reason, detail = "report-failed", str(error)
    on_stop()
    if reason in {"cancelled", "store-failure", "report-failed"}:
        with queue_store.edit(root) as entries:
            for item in entries:
                if item["status"] == "running":
                    previous = item.get("result")
                    item["result"] = {
                        "outcome": "interrupted",
                        "reason": reason,
                        "phase": "",
                        "url": "",
                        "detail": detail,
                        "run_id": run_dir.name,
                        "ended_at": runner.clock(),
                        "started_at": previous.get("started_at")
                        if isinstance(previous, dict)
                        else None,
                    }
                    _interrupt(item, run_dir.name, reason)
    return finalize(root, run_dir, until, runner.clock(), reason, detail)
