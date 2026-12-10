"""Give each job a route, and run it on the runner that the route picks."""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from typing import Literal

from orchestra.canon.agent_config import AgentSettings, Policy, RunnerSpec
from orchestra.canon.types import JsonObject
from orchestra.conductor.agents import AgentAdapter, AgentJob, AgentResult, ErrorKind, load_adapter
from orchestra.conductor.agents.ledger import Clock, Ledger
from orchestra.conductor.agents.selection import Route, route_for, select_runner
from orchestra.score.planning.work_item import WorkItem

DEFAULT_SIZE = "M"

AdapterFor = Callable[[RunnerSpec], AgentAdapter]


class NoRunner(RuntimeError):
    """No runner can take the job now; a later run may."""


@dataclass(frozen=True)
class JobRoute:
    tier: str
    profile: str | None = None
    needs: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Pick:
    runner: RunnerSpec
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


@dataclass(frozen=True, kw_only=True)
class RoutedResult(AgentResult):
    pick: Pick


def configured_adapter(runner: RunnerSpec) -> AgentAdapter:
    return load_adapter(runner.adapter)


def task_route(settings: AgentSettings, item: WorkItem) -> JobRoute:
    tier = settings.sizes[item.size or DEFAULT_SIZE]
    return JobRoute(tier, item.profile, frozenset(item.needs))


def role_route(settings: AgentSettings, role: Literal["repair", "review", "outcome"]) -> JobRoute:
    tier = settings.roles.get(role) or settings.roles["review"]
    return JobRoute(tier)


def _climb(settings: AgentSettings, job: JobRoute) -> Iterator[tuple[str, Route]]:
    """The route of a job, then the pool of each higher tier."""
    first = route_for(settings, job.tier, profile=job.profile, needs=job.needs)
    yield job.tier, first
    for tier in settings.tier_order[settings.tier_order.index(job.tier) + 1 :]:
        higher = route_for(settings, tier, needs=job.needs)
        yield tier, replace(higher, min_context=first.min_context)


def can_serve(settings: AgentSettings, job: JobRoute) -> bool:
    """Whether some runner has the capabilities, whatever its pause and quota state."""
    return any(
        select_runner(settings, route, (), time.time, random.Random()).runner is not None
        for _, route in _climb(settings, job)
    )


class Router:
    def __init__(
        self,
        settings: AgentSettings,
        ledger: Ledger,
        adapter_for: AdapterFor = configured_adapter,
        clock: Clock = time.time,
        rng: random.Random | None = None,
    ) -> None:
        self.settings: AgentSettings = settings
        self._ledger: Ledger = ledger
        self._adapter_for: AdapterFor = adapter_for
        self._clock: Clock = clock
        self._rng: random.Random = rng or random.Random()
        self._lock: threading.Lock = threading.Lock()

    def run(self, route: JobRoute, job: AgentJob) -> RoutedResult:
        with self._lock:
            pick = self._pick(route)
            adapter = self._adapter_for(pick.runner)
            ticket = self._ledger.start(pick.runner.name, pick.pool)
        error_kind: ErrorKind = "crash"
        try:
            result = adapter.run(replace(job, model=pick.runner.model))
            error_kind = result.error_kind
        finally:
            self._ledger.end(ticket, pick.runner.name, error_kind)
        return RoutedResult(
            status=result.status,
            error_kind=result.error_kind,
            final_text=result.final_text,
            runner=pick.runner.name,
            model=result.model,
            files_changed=result.files_changed,
            tokens_total=result.tokens_total,
            cost_usd=result.cost_usd,
            duration_s=result.duration_s,
            transcript=result.transcript,
            pick=pick,
        )

    def _pick(self, job: JobRoute) -> Pick:
        history = self._ledger.lines()
        dropped: list[str] = []
        moves: list[str] = []
        left: tuple[str, str] | None = None
        for tier, route in _climb(self.settings, job):
            if left is not None:
                moves.append(f"{left[0]} -> {tier}: {left[1]}")
            selection = select_runner(self.settings, route, history, self._clock, self._rng)
            dropped += [f"{item.runner}: {item.step}" for item in selection.dropped]
            if selection.runner is not None:
                return Pick(
                    selection.runner, route.pool, route.policy, tuple(dropped), tuple(moves)
                )
            if selection.returns_at is not None:
                break
            steps = dict.fromkeys(item.step for item in selection.dropped)
            left = tier, f"no runner passes {', '.join(steps)}"
        raise NoRunner(f"no runner can take the job; dropped {', '.join(dropped)}")
