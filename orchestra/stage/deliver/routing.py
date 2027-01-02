"""Give each job a route, and run it on the runner that the route picks."""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable, Collection, Iterator
from dataclasses import dataclass, replace
from typing import Literal

from orchestra.canon.types import JsonObject
from orchestra.conductor.agents import AgentAdapter, AgentJob, AgentResult, load_adapter
from orchestra.conductor.agents.ledger import Clock, Ledger
from orchestra.conductor.agents.selection import Route, Selection, route_for, select_runner
from orchestra.config.agent_config import AgentSettings, Policy, RunnerSpec
from orchestra.score.planning.work_item import WorkItem
from orchestra.stage.deliver.progress import (
    Progress,
    excerpt_text,
    json_object,
    json_strings,
    timestamp_from_unix,
)
from orchestra.tools.errors import OrchestraError

AdapterFor = Callable[[RunnerSpec], AgentAdapter]
Sleep = Callable[[float], None]
Report = Callable[[str], None]


class NoRunner(OrchestraError, RuntimeError):
    """No runner can take the job now; a later run may."""


@dataclass(frozen=True)
class RunnerFlags:
    """The `--prefer`, `--exclude` and `--runner` choices of one run."""

    prefer: tuple[str, ...] = ()
    exclude: tuple[str, ...] = ()
    runner: str | None = None

    def names(self) -> tuple[str, ...]:
        forced = () if self.runner is None else (self.runner,)
        return (*self.prefer, *self.exclude, *forced)


NO_FLAGS = RunnerFlags()


@dataclass(frozen=True)
class JobRoute:
    tier: str
    profile: str | None = None
    needs: frozenset[str] = frozenset()
    moves: tuple[str, ...] = ()


@dataclass(frozen=True)
class Pick:
    runner: RunnerSpec
    tier: str
    pool: tuple[str, ...]
    policy: Policy
    dropped: tuple[str, ...]
    tier_moves: tuple[str, ...]

    def record(self) -> JsonObject:
        return {
            "pool": list(self.pool),
            "policy": self.policy,
            "dropped": list(self.dropped),
            "tier_moves": list(self.tier_moves),
        }


@dataclass(frozen=True)
class Claim:
    """A runner that the ledger counts as busy with one job."""

    pick: Pick
    adapter: AgentAdapter
    ticket: str


@dataclass(frozen=True, kw_only=True)
class RoutedResult(AgentResult):
    pick: Pick


def configured_adapter(runner: RunnerSpec) -> AgentAdapter:
    return load_adapter(runner.adapter)


def task_route(settings: AgentSettings, item: WorkItem) -> JobRoute:
    if item.profile is not None and item.profile not in settings.profiles:
        raise NoRunner(f"task {item.subject} names an undefined profile: {item.profile}")
    tier = settings.sizes[item.dispatch_size()]
    return JobRoute(tier, item.profile, frozenset(item.needs))


def role_route(
    settings: AgentSettings,
    role: Literal["repair", "review", "outcome", "triage", "plan", "tour"],
    needs: frozenset[str] = frozenset(),
) -> JobRoute:
    tier = settings.roles.get(role) or settings.roles["review"]
    return JobRoute(tier, needs=needs)


def _climb(
    settings: AgentSettings, job: JobRoute, flags: RunnerFlags
) -> Iterator[tuple[str, Route]]:
    """The route of a job, then the pool of each higher tier unless a runner is forced."""
    first = route_for(settings, job.tier, profile=job.profile, needs=job.needs)
    if job.moves:
        tier_route = route_for(settings, job.tier, needs=job.needs)
        first = replace(tier_route, min_context=first.min_context)
    if flags.runner is not None:
        yield job.tier, replace(first, pool=(flags.runner,), policy="preference")
        return
    exclude = frozenset(flags.exclude)
    yield job.tier, replace(first, prefer=flags.prefer, exclude=exclude)
    for tier in settings.tier_order[settings.tier_order.index(job.tier) + 1 :]:
        higher = route_for(settings, tier, needs=job.needs)
        yield (
            tier,
            replace(higher, min_context=first.min_context, prefer=flags.prefer, exclude=exclude),
        )


def can_serve(settings: AgentSettings, job: JobRoute, flags: RunnerFlags = NO_FLAGS) -> bool:
    """Whether some runner has the capabilities, whatever its pause and quota state."""
    return any(
        select_runner(settings, route, (), time.time, random.Random()).runner is not None
        for _, route in _climb(settings, job, flags)
    )


def moved_up(
    settings: AgentSettings, job: JobRoute, reason: str, flags: RunnerFlags = NO_FLAGS
) -> JobRoute:
    """The route one tier up; the same route when no higher tier can serve the job."""
    higher = settings.tier_order[settings.tier_order.index(job.tier) + 1 :]
    if not higher or flags.runner is not None:
        return job
    move = f"{job.tier} -> {higher[0]}: {reason}"
    moved = replace(job, tier=higher[0], moves=(*job.moves, move))
    return moved if can_serve(settings, moved, flags) else job


class Router:
    def __init__(
        self,
        settings: AgentSettings,
        ledger: Ledger,
        adapter_for: AdapterFor = configured_adapter,
        clock: Clock = time.time,
        rng: random.Random | None = None,
        sleep: Sleep = time.sleep,
        flags: RunnerFlags = NO_FLAGS,
        *,
        progress: Progress,
    ) -> None:
        self.settings: AgentSettings = settings
        self.flags: RunnerFlags = flags
        self._ledger: Ledger = ledger
        self._adapter_for: AdapterFor = adapter_for
        self._clock: Clock = clock
        self._rng: random.Random = rng or random.Random()
        self._sleep: Sleep = sleep
        self._lock: threading.Lock = threading.Lock()
        self._progress: Progress = progress
        self._quota_waits: dict[object, float] = {}

    def claim(
        self,
        job: JobRoute,
        failed: Collection[str],
        report: Report,
        *,
        phase: str,
        role: str,
        task: str,
        members: Collection[str] = (),
    ) -> Claim | NoRunner:
        """Wait or move up tiers until a runner that has not failed the job is free."""
        if role == "batch" and not members:
            raise ValueError("a batch job needs members")
        dropped: dict[str, None] = {}
        moves = list(job.moves)
        left: tuple[str, str] | None = None
        for tier, route in _climb(self.settings, job, self.flags):
            if left is not None:
                moves.append(f"{left[0]} -> {tier}: {left[1]}")
            while True:
                with self._lock:
                    selection = self._select(route, failed)
                    dropped.update(
                        dict.fromkeys(f"{item.runner}: {item.step}" for item in selection.dropped)
                    )
                    if selection.runner is not None:
                        runner = selection.runner
                        pick = Pick(
                            runner, tier, route.pool, route.policy, tuple(dropped), tuple(moves)
                        )
                        adapter = self._adapter_for(runner)
                        ticket = self._ledger.start(runner.name, route.pool, phase, role, task)
                        self._note_route(role, task, pick, ticket)
                        return Claim(pick, adapter, ticket)
                if selection.returns_at is None:
                    break
                wait = max(selection.returns_at - self._clock(), 0.0)
                if wait > self.settings.quota_wait_max_s:
                    break
                report(f"no runner is left in tier {tier}; waiting {wait:.0f}s")
                self._note_wait(role, task, tier, wait, selection.returns_at, members)
            left = tier, self._why_left(selection)
        self._note_unrouted(
            role,
            task,
            left[0] if left is not None else job.tier,
            tuple(dropped),
            tuple(moves),
            members,
        )
        return NoRunner(
            f"no runner can take the job now; a later run may succeed "
            f"(dropped {', '.join(dropped)})"
        )

    def _note_route(self, role: str, task: str, pick: Pick, ticket: str) -> None:
        summary = f"{role} {task}: {pick.runner.name}"
        if pick.tier_moves:
            summary = f"{summary}; {pick.tier_moves[-1]}"
        policy: str = pick.policy
        self._progress.structured_event(
            "ROUTING",
            summary,
            group=role,
            scope=task,
            stats=json_object(dropped=len(pick.dropped), tier_moves=len(pick.tier_moves)),
            fields=json_object(
                runner=pick.runner.name,
                tier=pick.tier,
                policy=policy,
                pool=json_strings(pick.pool),
                dropped=json_strings(pick.dropped),
                tier_moves=json_strings(pick.tier_moves),
                job_id=ticket,
            ),
        )

    def _note_unrouted(
        self,
        role: str,
        task: str,
        tier: str,
        dropped: tuple[str, ...],
        moves: tuple[str, ...],
        members: Collection[str],
    ) -> None:
        fields = json_object(
            tier=tier,
            dropped=json_strings(dropped),
            tier_moves=json_strings(moves),
        )
        if members:
            fields["members"] = json_strings(members)
        self._progress.structured_event(
            "ROUTING",
            f"no runner can take the job; dropped {', '.join(dropped)}",
            group=role,
            scope=task,
            issue="no-runner",
            excerpt=excerpt_text(", ".join(dropped)),
            fields=fields,
        )

    def _note_wait(
        self,
        role: str,
        task: str,
        tier: str,
        wait: float,
        returns_at: float,
        members: Collection[str],
    ) -> None:
        until = timestamp_from_unix(returns_at)
        wait_id = object()
        fields = json_object(tier=tier, wait_s=wait, waiting_until=until)
        if members:
            fields["members"] = json_strings(members)
        try:
            with self._lock:
                self._quota_waits[wait_id] = returns_at
                self._update_wait_state(self._progress)
            self._progress.structured_event(
                "WAIT",
                f"no runner is left in tier {tier}; waiting {wait:.0f}s",
                group=role,
                scope=task,
                issue="quota",
                stats=json_object(wait_s=wait),
                fields=fields,
            )
            self._sleep(wait)
        finally:
            with self._lock:
                self._quota_waits.pop(wait_id, None)
                self._update_wait_state(self._progress)

    def _update_wait_state(self, progress: Progress) -> None:
        if self._quota_waits:
            progress.update_run(
                status="waiting",
                waiting_until=timestamp_from_unix(min(self._quota_waits.values())),
                waiting_reason="quota",
            )
        else:
            progress.update_run(status="running", clear_waiting=True)

    def run(self, claim: Claim, job: AgentJob) -> RoutedResult:
        runner = claim.pick.runner
        try:
            result = claim.adapter.run(replace(job, model=runner.model))
        except KeyboardInterrupt:
            self._ledger.end(claim.ticket, runner.name, "none")
            raise
        except Exception:
            self._ledger.end(claim.ticket, runner.name, "crash")
            raise
        self._ledger.end(claim.ticket, runner.name, result.error_kind)
        return RoutedResult(
            status=result.status,
            error_kind=result.error_kind,
            final_text=result.final_text,
            runner=runner.name,
            model=result.model,
            files_changed=result.files_changed,
            tokens_total=result.tokens_total,
            cost_usd=result.cost_usd,
            duration_s=result.duration_s,
            transcript=result.transcript,
            opened_paths=list(result.opened_paths),
            pick=claim.pick,
        )

    def _select(self, route: Route, failed: Collection[str]) -> Selection:
        history = self._ledger.lines()
        return select_runner(self.settings, route, history, self._clock, self._rng, failed)

    def _why_left(self, selection: Selection) -> str:
        if selection.returns_at is not None:
            return f"the wait passes quota_wait_max_s {self.settings.quota_wait_max_s}"
        steps = dict.fromkeys(item.step for item in selection.dropped)
        if "failed" in steps:
            return "every capable runner failed the job"
        return f"no runner passes {', '.join(steps)}"
