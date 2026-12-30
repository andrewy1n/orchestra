from __future__ import annotations

import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from orchestra.conductor.agents.ledger import (
    JobEnd,
    JobStart,
    Ledger,
    LedgerError,
    LedgerLine,
    ledger_path,
)
from orchestra.conductor.agents.selection import (
    Dropped,
    Route,
    Selection,
    route_for,
    select_runner,
)
from orchestra.conductor.agents.types import ErrorKind
from orchestra.config.agent_config import (
    AgentSettings,
    Policy,
    ProfileSpec,
    Quota,
    RunnerSpec,
    TierSpec,
)
from orchestra.tools.git import Git

NOW = 1_000_000.0
POOL = ("a", "b", "c")


def settings(*runners: RunnerSpec) -> AgentSettings:
    specs = {name: RunnerSpec(name=name, adapter="claude-cli") for name in POOL}
    specs.update({runner.name: runner for runner in runners})
    return AgentSettings(
        runners=specs,
        tier_order=("light",),
        tiers={"light": TierSpec(pool=POOL, policy="least-used")},
        sizes={},
        roles={},
        profiles={
            "careful": ProfileSpec(pool=("c", "a"), min_context=100),
            "large": ProfileSpec(min_context=100),
        },
        pause_after_faults=3,
        cooldown_s=900,
    )


def runner(
    name: str,
    *,
    tags: tuple[str, ...] = (),
    context: int | None = None,
    weight: int = 1,
    quota: Quota | None = None,
) -> RunnerSpec:
    return RunnerSpec(
        name=name,
        adapter="claude-cli",
        tags=frozenset(tags),
        context=context,
        weight=weight,
        quota=quota,
    )


def start(name: str, ago: float, pool: tuple[str, ...] = POOL) -> JobStart:
    return JobStart(job="j", runner=name, pool=pool, at=NOW - ago)


def end(name: str, kind: ErrorKind, ago: float) -> JobEnd:
    return JobEnd(job="j", runner=name, error_kind=kind, at=NOW - ago)


def pick(
    config: AgentSettings,
    *history: LedgerLine,
    policy: Policy = "preference",
    pool: tuple[str, ...] = POOL,
    needs: tuple[str, ...] = (),
    min_context: int | None = None,
    now: float = NOW,
) -> Selection:
    route = Route(pool=pool, policy=policy, needs=frozenset(needs), min_context=min_context)
    return select_runner(config, route, history, lambda: now, random.Random(7))


def picked(selection: Selection) -> str | None:
    return None if selection.runner is None else selection.runner.name


def test_tier_route_takes_the_tier_pool_and_policy() -> None:
    assert route_for(settings(), "light", needs=["python"]) == Route(
        pool=POOL, policy="least-used", needs=frozenset({"python"})
    )


def test_profile_pool_replaces_the_tier_pool_and_uses_preference() -> None:
    assert route_for(settings(), "light", profile="careful") == Route(
        pool=("c", "a"), policy="preference", min_context=100
    )


def test_profile_without_a_pool_keeps_the_tier_pool_and_policy() -> None:
    assert route_for(settings(), "light", profile="large") == Route(
        pool=POOL, policy="least-used", min_context=100
    )


def test_runner_without_every_needed_tag_is_dropped() -> None:
    config = settings(runner("a", tags=("python",)), runner("b", tags=("python", "frontend")))

    selection = pick(config, needs=("python", "frontend"))

    assert picked(selection) == "b"
    assert selection.dropped == (Dropped("a", "needs"), Dropped("c", "needs"))


def test_runner_below_or_without_min_context_is_dropped() -> None:
    config = settings(runner("a", context=99), runner("c", context=100))

    selection = pick(config, min_context=100)

    assert picked(selection) == "c"
    assert selection.dropped == (Dropped("a", "min_context"), Dropped("b", "min_context"))


def test_runner_pauses_after_the_configured_faults_in_a_row() -> None:
    faults = (end("a", "rate_limit", 30), end("a", "auth", 20), end("a", "crash", 10))

    assert picked(pick(settings(), *faults[:2])) == "a"
    selection = pick(settings(), *faults)

    assert picked(selection) == "b"
    assert selection.dropped == (Dropped("a", "paused"),)


def test_paused_runner_returns_after_the_cooldown() -> None:
    faults = [end("a", "crash", 10)] * 3

    assert picked(pick(settings(), *faults, now=NOW + 889)) == "b"
    assert picked(pick(settings(), *faults, now=NOW + 890)) == "a"


def test_one_more_fault_after_the_cooldown_pauses_again() -> None:
    faults = [*[end("a", "crash", 2000)] * 3, end("a", "crash", 10)]

    assert picked(pick(settings(), *faults)) == "b"


def test_healthy_job_ends_the_fault_streak() -> None:
    history = (
        end("a", "crash", 40),
        end("a", "crash", 30),
        end("a", "none", 20),
        end("a", "crash", 10),
    )

    assert picked(pick(settings(), *history)) == "a"


def test_output_fault_neither_counts_nor_ends_the_streak() -> None:
    two = (end("a", "crash", 40), end("a", "crash", 30), end("a", "output", 20))

    assert picked(pick(settings(), *two)) == "a"
    assert picked(pick(settings(), *two, end("a", "crash", 10))) == "b"


def test_runner_at_its_quota_is_dropped_until_the_window_moves() -> None:
    config = settings(runner("a", quota=Quota(window_s=100, max_jobs=2)))

    assert picked(pick(config, start("a", 100), start("a", 50))) == "a"
    selection = pick(config, start("a", 99), start("a", 50))

    assert picked(selection) == "b"
    assert selection.dropped == (Dropped("a", "quota"),)


def test_no_runner_left_reports_the_earliest_return() -> None:
    config = settings(runner("b", quota=Quota(window_s=500, max_jobs=2)))
    history = (
        *[end("a", "crash", 10)] * 3,
        start("b", 400),
        start("b", 300),
        start("b", 200),
    )

    selection = pick(config, *history, pool=("a", "b"))

    assert selection.runner is None
    assert selection.dropped == (Dropped("a", "paused"), Dropped("b", "quota"))
    assert selection.returns_at == NOW + 200


def test_paused_runner_at_quota_returns_when_both_clear() -> None:
    config = settings(runner("a", quota=Quota(window_s=5000, max_jobs=1)))

    selection = pick(config, start("a", 10), *[end("a", "crash", 10)] * 3, pool=("a",))

    assert selection.returns_at == NOW + 4990


def test_no_capable_runner_has_no_return_time() -> None:
    selection = pick(settings(), needs=("rust",))

    assert selection.runner is None
    assert selection.returns_at is None


def test_preference_takes_the_first_runner_in_pool_order() -> None:
    assert picked(pick(settings(), start("a", 1), pool=("b", "a"))) == "b"


def test_least_used_counts_the_last_day_and_breaks_a_tie_by_pool_order() -> None:
    history = (start("a", 10), start("b", 90_000), start("b", 90_000))

    assert picked(pick(settings(), *history, policy="least-used")) == "b"


@pytest.mark.parametrize(("last", "following"), [("a", "b"), ("b", "c"), ("c", "a")])
def test_round_robin_takes_the_runner_after_the_last_pick(last: str, following: str) -> None:
    other_pool = start("b", 1, pool=("b", "c"))

    selection = pick(settings(), start(last, 10), other_pool, policy="round-robin")

    assert picked(selection) == following


def test_round_robin_starts_at_the_front_and_skips_dropped_runners() -> None:
    config = settings(runner("b", quota=Quota(window_s=100, max_jobs=1)))
    full = start("b", 5, pool=("b",))

    assert picked(pick(config, policy="round-robin")) == "a"
    assert picked(pick(config, full, start("a", 1), policy="round-robin")) == "c"


def test_weighted_draws_by_weight_from_the_seeded_source() -> None:
    config = settings(runner("a", weight=1), runner("b", weight=9), runner("c", tags=("x",)))
    route = Route(pool=("a", "b"), policy="weighted")

    def draws(seed: int) -> list[str | None]:
        rng = random.Random(seed)
        return [picked(select_runner(config, route, (), lambda: NOW, rng)) for _ in range(1000)]

    counts = Counter(draws(7))

    assert draws(7) == draws(7)
    assert 850 < counts["b"] < 950
    assert counts["a"] + counts["b"] == 1000


def test_ledger_writes_a_start_and_an_end_line_for_a_later_run(tmp_path: Path) -> None:
    path = tmp_path / "orchestra" / "runners.jsonl"
    times = iter([1.0, 2.0])
    ledger = Ledger(path, lambda: next(times))

    job = ledger.start("a", POOL)
    ledger.end(job, "a", "rate_limit")

    assert Ledger(path).lines() == [
        JobStart(job, "a", POOL, 1.0),
        JobEnd(job, "a", "rate_limit", 2.0),
    ]


def test_missing_ledger_has_no_lines(tmp_path: Path) -> None:
    assert Ledger(tmp_path / "runners.jsonl").lines() == []


def test_parallel_jobs_keep_every_ledger_line_whole(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path / "runners.jsonl")
    pool = tuple(f"runner-{number}" for number in range(2000))

    with ThreadPoolExecutor(8) as threads:
        list(threads.map(lambda _: ledger.start("a", pool), range(40)))

    assert len(ledger.lines()) == 40


@pytest.mark.parametrize(
    "line",
    [
        "not json",
        '{"event": "start", "job": "j", "runner": "a", "at": 1}',
        '{"event": "end", "job": "j", "runner": "a", "at": 1, "error_kind": "odd"}',
    ],
)
def test_unreadable_ledger_line_fails_the_read(tmp_path: Path, line: str) -> None:
    path = tmp_path / "runners.jsonl"
    path.write_text(line + "\n", encoding="utf-8")

    with pytest.raises(LedgerError, match=r"runners\.jsonl:1"):
        Ledger(path).lines()


def test_every_worktree_shares_the_ledger_in_the_git_common_dir(tmp_path: Path) -> None:
    primary = tmp_path / "primary"
    primary.mkdir()
    git = Git(primary)
    git.run("init", "-q")
    git.run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "i", "--allow-empty")
    git.run("worktree", "add", "-q", str(tmp_path / "other"))

    expected = primary.resolve() / ".git" / "orchestra" / "deliver" / "runners.jsonl"
    assert ledger_path(primary) == expected
    assert ledger_path(tmp_path / "other") == expected
