"""A delivery that runs now, for the end-to-end tests and the screen capture."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from orchestra.canon.types import JsonObject
from orchestra.conductor.agents.milestone_runs import DRIVER_LOCK, milestone_dir, milestone_root
from orchestra.conductor.agents.telemetry import (
    DeliverEvent,
    JobEndEntry,
    JobStartEntry,
    RunState,
    append_event,
    append_job,
    events_path,
    jobs_path,
    phase_deliver_dir,
    run_state_path,
    write_run_state,
)
from orchestra.conductor.verification.levels.progress import watch_checks

LiveMode = Literal["agent", "checks"]
OUTPUT = """\
collected 214 items

tests/shop/test_cart.py ..........................              [ 12%]
tests/shop/test_tax.py ....................F...                 [ 23%]
"""
REVIEW = """\
I read the diff and the tests of the cart.

```
verdict: NEEDS_WORK
findings:
  - task: phase
    kind: behavior-bug
    expected: The total includes the tax of each item.
    observed: The total drops the tax when the cart has one item.
    severity: major
    blocking: true
    requirement: R1
    trigger: Open a cart with one item.
    consequence: The buyer pays too little.
    locations: shop/cart.py:41
  - task: phase
    kind: missing-test
    expected: A test covers an empty cart.
    observed: No test opens an empty cart.
    severity: minor
    blocking: false
    requirement: R2
    trigger: Open an empty cart.
    consequence: A later change can break the empty cart.
    locations: tests/shop/test_cart.py:1
integration:
  interfaces: Only the cart page reads the total.
  assumptions: The tax rate comes from the store settings.
  invariants: The total is never negative.
  conflicts: none
```
"""


def write_milestone_lock(store_root: Path, slug: str) -> None:
    directory = milestone_dir(store_root, slug)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / DRIVER_LOCK).touch()


def hold_milestone_runs(store_root: Path) -> None:
    """Show each seeded milestone delivery as running until this process ends."""
    for path in milestone_root(store_root).glob(f"*/{DRIVER_LOCK}"):
        descriptor = os.open(path, os.O_RDWR)
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)


def end_live_run(store_root: Path, phase: str) -> None:
    directory = phase_deliver_dir(store_root, phase)
    shutil.rmtree(directory / "checks", ignore_errors=True)
    for path in (
        run_state_path(store_root, phase),
        jobs_path(store_root, phase),
        events_path(store_root, phase),
        *directory.glob("*.transcript"),
    ):
        path.unlink(missing_ok=True)


def seed_live_run(store_root: Path, phase: str, now: datetime, mode: LiveMode) -> None:
    """Write a run that this process keeps alive. Replace an earlier one."""
    end_live_run(store_root, phase)
    run = _Run(store_root, phase, now)
    run.state("build" if mode == "agent" else "verify")
    run.job("build", "cart-total", 31, 12, "claude-sonnet-5-5", _BUILD, cost=0.84)
    run.event(18, "MERGE", "wave-1", "cart-total merged")
    if mode == "agent":
        run.job("build", "cart-page", 4, None, "gpt-5.5", _RUNNING)
        return
    run.job("review", phase, 17, 5, "claude-opus-5-5", [_say(REVIEW)], cost=1.12)
    run.event(12, "VERIFY", "review", "review: NEEDS_WORK")
    run.job("repair", "r1-lane-1", 11, 6, "grok-4.7", _BUILD, cost=0.2)
    run.checks()


class _Run:
    def __init__(self, store_root: Path, phase: str, now: datetime) -> None:
        self.root = store_root
        self.phase = phase
        self.now = now
        self.jobs = 0

    def ago(self, minutes: float) -> str:
        return (self.now - timedelta(minutes=minutes)).isoformat()

    def state(self, stage: str) -> None:
        write_run_state(
            self.root,
            RunState(
                pid=os.getpid(),
                phase=self.phase,
                status="running",
                stage=stage,
                started_at=self.ago(34),
                updated_at=self.ago(0),
            ),
        )

    def event(
        self, minutes: float, kind: Literal["MERGE", "VERIFY"], group: str, text: str
    ) -> None:
        append_event(
            self.root,
            self.phase,
            DeliverEvent(
                at=self.ago(minutes),
                group=group,
                scope=self.phase,
                kind=kind,
                summary=text,
                fields={"passed": False} if kind == "VERIFY" else {},
            ),
        )

    def job(
        self,
        role: str,
        name: str,
        started: float,
        length: float | None,
        model: str,
        lines: list[JsonObject],
        cost: float | None = None,
    ) -> None:
        self.jobs += 1
        job_id = f"{self.jobs:04}"
        transcript = f"{job_id}-{role}-{name}.transcript"
        append_job(
            self.root,
            self.phase,
            JobStartEntry(
                job_id=job_id,
                at=self.ago(started),
                role=role,
                name=name,
                runner="e2e",
                model=model,
                transcript_file=transcript,
            ),
        )
        start = self.now - timedelta(minutes=started)
        path = phase_deliver_dir(self.root, self.phase) / transcript
        with path.open("w", encoding="utf-8") as handle:
            for index, line in enumerate(lines):
                stamp = (start + timedelta(seconds=12 * (index + 1))).isoformat()
                handle.write(json.dumps({**line, "timestamp": stamp}) + "\n")
        if length is None:
            return
        append_job(
            self.root,
            self.phase,
            JobEndEntry(
                role=role,
                name=name,
                runner="e2e",
                status="ok",
                error_kind="none",
                duration_s=length * 60,
                pool=("e2e",),
                policy="preference",
                dropped=(),
                tier_moves=(),
                job_id=job_id,
                at=self.ago(started - length),
                tokens_total=1_240_000,
                cost_usd=cost,
                model=model,
                transcript_file=transcript,
            ),
        )

    def checks(self) -> None:
        moment = self.now - timedelta(seconds=95)
        watch = watch_checks(
            self.root,
            self.phase,
            trigger="phase-verify",
            scope=self.phase,
            revision="e2e0" * 10,
            clock=lambda: moment.timestamp(),
        )
        if watch is None:
            raise RuntimeError(f"{self.phase} has no delivery directory")
        done = {"lint": 2.0, "types": 24.0, "imports": 3.0, "test-canon": 41.0}
        watch.planned((*done, "test-shop", "test-pages", "docs", "screens"))
        for name, seconds in done.items():
            watch.started(name)
            watch.finished(
                name,
                "pass",
                seconds=seconds,
                queued_s=0.0,
                reason="",
                reused=False,
                output="All checks passed.\n",
            )
        watch.finished(
            "docs",
            "skip",
            seconds=0.0,
            queued_s=0.0,
            reason="no changed file in scope",
            reused=False,
            output="",
        )
        moment = self.now - timedelta(seconds=25)
        watch.started("test-shop")
        watch.output("test-shop").write_text(OUTPUT, encoding="utf-8")


def _message(role: str, block: JsonObject) -> JsonObject:
    return {"type": role, "message": {"content": [block]}}


def _say(text: str) -> JsonObject:
    return _message("assistant", {"type": "text", "text": text})


def _call(call: str, name: str, given: JsonObject) -> JsonObject:
    return _message("assistant", {"type": "tool_use", "id": call, "name": name, "input": given})


def _result(call: str, output: str, *, failed: bool = False) -> JsonObject:
    return _message(
        "user",
        {"type": "tool_result", "tool_use_id": call, "content": output, "is_error": failed},
    )


_BUILD: list[JsonObject] = [
    _say("I read the cart first. The tax belongs in the total."),
    _call("1", "Read", {"file_path": "shop/cart.py"}),
    _result("1", "def total(items): ..."),
    _call("2", "Grep", {"pattern": "def tax"}),
    _result("2", "shop/tax.py:8"),
    _call(
        "3",
        "Edit",
        {
            "file_path": "shop/cart.py",
            "old_string": "return sum(prices)",
            "new_string": "return sum(prices) + tax(prices)",
        },
    ),
    _result("3", "ok"),
    _call("4", "Bash", {"command": "pytest tests/shop/test_cart.py"}),
    _result("4", "Exit code 1\n1 failed, 25 passed", failed=True),
    _say("One test still uses the old total. I correct the test."),
    _call("5", "Bash", {"command": "pytest tests/shop"}),
    _result("5", "26 passed"),
    _say("The total now includes the tax. All 26 tests pass."),
]
_RUNNING: list[JsonObject] = [
    *_BUILD[:-3],
    _call("6", "Bash", {"command": "pytest tests/shop tests/pages --maxfail=1"}),
]
