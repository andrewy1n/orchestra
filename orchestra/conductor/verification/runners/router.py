"""Choose one check runner from the estimates, the routing policy and the preference."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from orchestra.conductor.verification.runners.base import RunnerEstimate
from orchestra.config.runner_config import CheckRunnerPolicy


def choose_runner(
    pool: Sequence[str],
    estimates: Mapping[str, RunnerEstimate],
    *,
    policy: CheckRunnerPolicy,
    prefer_remote_within_s: int | None = None,
) -> str:
    """Return the chosen runner name for one attempt over `pool`."""
    if not pool:
        raise ValueError("a routing pool needs at least one runner")
    available = [
        (name, estimates[name]) for name in pool if name in estimates and estimates[name].available
    ]
    if not available:
        return pool[0]
    if policy == "preference":
        return available[0][0]
    best_name, best = min(available, key=lambda item: _finish(item[1]))
    if prefer_remote_within_s is not None:
        limit = _finish(best) + prefer_remote_within_s
        remote = [
            (name, estimate)
            for name, estimate in available
            if estimate.remote and _finish(estimate) <= limit
        ]
        if remote:
            return min(remote, key=lambda item: _finish(item[1]))[0]
    return best_name


def _finish(estimate: RunnerEstimate) -> float:
    if estimate.queue_s is None or estimate.run_s is None:
        raise ValueError("an available estimate needs a queue and run time")
    return float(estimate.queue_s) + float(estimate.run_s)
