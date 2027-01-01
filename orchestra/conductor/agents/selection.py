"""Choose the runner of one job from fixed filters, then the pool policy."""

from __future__ import annotations

import random
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

from orchestra.conductor.agents.ledger import Clock, JobEnd, JobStart, LedgerLine
from orchestra.conductor.agents.types import ErrorKind
from orchestra.config.agent_config import AgentSettings, Policy, Quota, RunnerSpec

DropStep = Literal["exclude", "needs", "min_context", "failed", "paused", "quota"]

_PAUSING_FAULTS: tuple[ErrorKind, ...] = ("rate_limit", "auth", "crash")
_LEAST_USED_SECONDS = 24 * 3600


@dataclass(frozen=True)
class Route:
    pool: tuple[str, ...]
    policy: Policy
    needs: frozenset[str] = frozenset()
    min_context: int | None = None
    prefer: tuple[str, ...] = ()
    exclude: frozenset[str] = frozenset()
    weights: Mapping[str, int] = MappingProxyType({})


@dataclass(frozen=True)
class Dropped:
    runner: str
    step: DropStep


@dataclass(frozen=True)
class Selection:
    """`returns_at` is set only when no runner is left and waiting can bring one back."""

    runner: RunnerSpec | None
    dropped: tuple[Dropped, ...]
    returns_at: float | None = None


def route_for(
    settings: AgentSettings,
    tier: str,
    *,
    profile: str | None = None,
    needs: Collection[str] = (),
) -> Route:
    spec = settings.tiers[tier]
    chosen = None if profile is None else settings.profiles[profile]
    pool, policy = spec.pool, spec.policy
    if chosen is not None and chosen.pool is not None:
        pool, policy = chosen.pool, "preference"
    return Route(
        pool=pool,
        policy=policy,
        needs=frozenset(needs),
        min_context=None if chosen is None else chosen.min_context,
        weights=spec.weights,
    )


def select_runner(
    settings: AgentSettings,
    route: Route,
    history: Sequence[LedgerLine],
    clock: Clock,
    rng: random.Random,
    failed: Collection[str] = (),
) -> Selection:
    now = clock()
    available: list[str] = []
    dropped: list[Dropped] = []
    returns: list[float] = []
    for name in route.pool:
        spec = settings.runners[name]
        if name in route.exclude:
            dropped.append(Dropped(name, "exclude"))
            continue
        if not route.needs <= spec.tags:
            dropped.append(Dropped(name, "needs"))
            continue
        if route.min_context is not None and (spec.context or 0) < route.min_context:
            dropped.append(Dropped(name, "min_context"))
            continue
        if name in failed:
            dropped.append(Dropped(name, "failed"))
            continue
        paused_until = _paused_until(settings, name, history)
        quota_until = _quota_until(spec.quota, name, history, now)
        if paused_until > now:
            dropped.append(Dropped(name, "paused"))
        elif quota_until > now:
            dropped.append(Dropped(name, "quota"))
        else:
            available.append(name)
            continue
        returns.append(max(paused_until, quota_until))
    if not available:
        return Selection(None, tuple(dropped), min(returns, default=None))
    picked = next((name for name in route.prefer if name in available), None)
    if picked is None:
        picked = _apply_policy(settings, route, available, history, now, rng)
    return Selection(settings.runners[picked], tuple(dropped))


def runner_paused_until(
    settings: AgentSettings, runner: str, history: Sequence[LedgerLine]
) -> float:
    """Unix time through which `runner` stays paused, or 0 when it is not paused."""
    return _paused_until(settings, runner, history)


def runner_fault_streak(runner: str, history: Sequence[LedgerLine]) -> int:
    """Pausing faults since the last healthy end. An output fault does not count or reset."""
    return _fault_run(runner, history)[0]


def runner_quota_until(
    quota: Quota | None, runner: str, history: Sequence[LedgerLine], now: float
) -> float:
    """Unix time through which `runner` is over its rolling quota, or 0 when it has room."""
    return _quota_until(quota, runner, history, now)


def runner_quota_starts(
    quota: Quota | None, runner: str, history: Sequence[LedgerLine], now: float
) -> tuple[float, ...]:
    """Start times inside the quota window, oldest first. Empty when the runner has no quota."""
    if quota is None:
        return ()
    return tuple(_starts_since(history, runner, now - quota.window_s))


def _fault_run(runner: str, history: Sequence[LedgerLine]) -> tuple[int, float]:
    faults = 0
    last_fault = 0.0
    for line in history:
        if not isinstance(line, JobEnd) or line.runner != runner:
            continue
        if line.error_kind == "none":
            faults = 0
        elif line.error_kind in _PAUSING_FAULTS:
            faults += 1
            last_fault = line.at
    return faults, last_fault


def _paused_until(settings: AgentSettings, runner: str, history: Sequence[LedgerLine]) -> float:
    faults, last_fault = _fault_run(runner, history)
    return last_fault + settings.cooldown_s if faults >= settings.pause_after_faults else 0.0


def _starts_since(history: Sequence[LedgerLine], runner: str, since: float) -> list[float]:
    return sorted(
        line.at
        for line in history
        if isinstance(line, JobStart) and line.runner == runner and line.at > since
    )


def _quota_until(
    quota: Quota | None, runner: str, history: Sequence[LedgerLine], now: float
) -> float:
    if quota is None:
        return 0.0
    starts = _starts_since(history, runner, now - quota.window_s)
    if len(starts) < quota.max_jobs:
        return 0.0
    return starts[len(starts) - quota.max_jobs] + quota.window_s


def _apply_policy(
    settings: AgentSettings,
    route: Route,
    available: Sequence[str],
    history: Sequence[LedgerLine],
    now: float,
    rng: random.Random,
) -> str:
    if route.policy == "least-used":
        since = now - _LEAST_USED_SECONDS
        return min(available, key=lambda name: len(_starts_since(history, name, since)))
    if route.policy == "round-robin":
        return _after_last_pick(route.pool, available, history)
    if route.policy == "weighted":
        weights = [route.weights.get(name, settings.runners[name].weight) for name in available]
        return rng.choices(available, weights=weights)[0]
    return available[0]


def _after_last_pick(
    pool: tuple[str, ...], available: Sequence[str], history: Sequence[LedgerLine]
) -> str:
    for line in reversed(history):
        if isinstance(line, JobStart) and line.pool == pool and line.runner in pool:
            after = pool.index(line.runner) + 1
            return next(name for name in (*pool[after:], *pool[:after]) if name in available)
    return available[0]
