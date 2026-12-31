from __future__ import annotations

import random
from pathlib import Path
from tempfile import TemporaryDirectory

from hypothesis import given, settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, precondition, rule

from orchestra.conductor.agents.ledger import JobEnd, JobStart, Ledger, LedgerLine
from orchestra.conductor.agents.selection import Route, Selection, select_runner
from orchestra.conductor.agents.types import ErrorKind
from orchestra.config.agent_config import AgentSettings, Policy, Quota, RunnerSpec

POOL = ("a", "b", "c")
POLICIES: tuple[Policy, ...] = ("preference", "least-used", "round-robin", "weighted")
FAULTS: tuple[ErrorKind, ...] = ("rate_limit", "auth", "crash")
KINDS: tuple[ErrorKind, ...] = ("none", "output", *FAULTS)
WINDOW = 60
MAX_JOBS = 2
COOLDOWN = 90
PAUSE_AFTER = 2


@settings(deadline=None)
@given(
    runner=st.text(),
    pool=st.lists(st.text()).map(tuple),
    tags=st.tuples(*[st.none() | st.text()] * 3),
    kind=st.sampled_from(KINDS),
    at=st.floats(allow_nan=False, allow_infinity=False),
)
def test_any_job_reads_back_as_it_was_written(
    runner: str,
    pool: tuple[str, ...],
    tags: tuple[str | None, str | None, str | None],
    kind: ErrorKind,
    at: float,
) -> None:
    with TemporaryDirectory() as directory:
        path = Path(directory) / "runners.jsonl"
        ledger = Ledger(path, lambda: at)

        job = ledger.start(runner, pool, *tags)
        ledger.end(job, runner, kind)

        assert Ledger(path).lines() == [
            JobStart(job, runner, pool, at, *tags),
            JobEnd(job, runner, kind, at),
        ]


class RunnerPoolMachine(RuleBasedStateMachine):
    def __init__(self) -> None:
        super().__init__()
        self.directory = TemporaryDirectory()
        self.path = Path(self.directory.name) / "runners.jsonl"
        self.now = 1_000_000.0
        self.ledger = Ledger(self.path, self.clock)
        self.expected: list[LedgerLine] = []
        self.running: dict[str, str] = {}
        self.config = AgentSettings(
            runners={
                name: RunnerSpec(
                    name=name, adapter="claude-cli", quota=Quota(window_s=WINDOW, max_jobs=MAX_JOBS)
                )
                for name in POOL
            },
            tier_order=(),
            tiers={},
            sizes={},
            roles={},
            profiles={},
            pause_after_faults=PAUSE_AFTER,
            cooldown_s=COOLDOWN,
        )

    def teardown(self) -> None:
        self.directory.cleanup()

    def clock(self) -> float:
        return self.now

    def select(self, policy: Policy, pool: tuple[str, ...] = POOL) -> Selection:
        route = Route(pool=pool, policy=policy)
        return select_runner(self.config, route, self.ledger.lines(), self.clock, random.Random(7))

    def is_paused(self, runner: str) -> bool:
        ends = [
            line
            for line in self.expected
            if isinstance(line, JobEnd) and line.runner == runner and line.error_kind != "output"
        ]
        recent = ends[-PAUSE_AFTER:]
        return (
            len(recent) == PAUSE_AFTER
            and all(line.error_kind in FAULTS for line in recent)
            and self.now < recent[-1].at + COOLDOWN
        )

    def recent_starts(self, runner: str) -> int:
        return sum(
            isinstance(line, JobStart) and line.runner == runner and line.at > self.now - WINDOW
            for line in self.expected
        )

    @rule(policy=st.sampled_from(POLICIES))
    def start_a_job(self, policy: Policy) -> None:
        free = {
            name
            for name in POOL
            if not self.is_paused(name) and self.recent_starts(name) < MAX_JOBS
        }
        selection = self.select(policy)
        if selection.runner is None:
            assert not free
            return
        name = selection.runner.name
        assert name in free
        self.record_start(name)

    @rule(name=st.sampled_from(POOL))
    def let_another_process_start_a_job_at_the_same_time(self, name: str) -> None:
        self.record_start(name)

    def record_start(self, name: str) -> None:
        job = self.ledger.start(name, POOL)
        self.running[job] = name
        self.expected.append(JobStart(job, name, POOL, self.now))

    @precondition(lambda self: bool(self.running))
    @rule(data=st.data(), kind=st.sampled_from(KINDS))
    def end_a_job(self, data: st.DataObject, kind: ErrorKind) -> None:
        job = data.draw(st.sampled_from(list(self.running)))
        name = self.running.pop(job)
        self.ledger.end(job, name, kind)
        self.expected.append(JobEnd(job, name, kind, self.now))

    @rule(seconds=st.integers(min_value=1, max_value=2 * COOLDOWN))
    def let_time_pass(self, seconds: int) -> None:
        self.now += seconds

    @rule()
    def lose_the_process_and_its_jobs(self) -> None:
        self.running.clear()
        self.ledger = Ledger(self.path, self.clock)

    @rule(
        policy=st.sampled_from(POLICIES), pool=st.sampled_from((POOL, *((name,) for name in POOL)))
    )
    def wait_for_a_blocked_pool(self, policy: Policy, pool: tuple[str, ...]) -> None:
        selection = self.select(policy, pool)
        if selection.runner is not None:
            return
        assert selection.returns_at is not None
        assert selection.returns_at > self.now
        self.now = selection.returns_at
        assert self.select(policy, pool).runner is not None

    @invariant()
    def ledger_holds_every_line_in_order(self) -> None:
        assert self.ledger.lines() == self.expected


TestRunnerPool = RunnerPoolMachine.TestCase
TestRunnerPool.settings = settings(max_examples=400, stateful_step_count=40, deadline=None)
