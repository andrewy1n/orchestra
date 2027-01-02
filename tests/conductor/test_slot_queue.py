from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from orchestra.conductor.verification.levels import budget

ROOT = Path(__file__).resolve().parents[2]

_ENTRY_WORKER = r"""
import json, os, sys, time
from pathlib import Path
from orchestra.conductor.verification.levels import budget
spec = json.loads(sys.argv[1])
ready = Path(spec["ready"])
release = Path(spec["release"])
entered = Path(spec["entered"])
if spec.get("raw_lock"):
    lane = Path(os.environ[budget.LOCK_DIR])
    lane.mkdir(parents=True, exist_ok=True)
    with budget.ProcessLock.open(lane) as lock:
        lock.acquire()
        ready.write_text("1", encoding="utf-8")
        while not release.exists():
            time.sleep(0.01)
    raise SystemExit(0)
def queued(name):
    if name is not None:
        ready.write_text("1", encoding="utf-8")
with budget.verification_slot(spec["name"], queued, predicted_s=spec.get("predicted")):
    entered.write_text("1", encoding="utf-8")
    while not release.exists():
        time.sleep(0.01)
"""


@dataclass
class Child:
    process: subprocess.Popen[str]
    ready: Path
    release_path: Path
    entered: Path

    def release(self) -> None:
        self.release_path.touch()

    def stop(self) -> None:
        if self.process.poll() is None:
            self.release_path.touch()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=3)

    def finish(self, timeout: int = 10) -> None:
        code = self.process.wait(timeout=timeout)
        out, err = self.process.communicate(timeout=1)
        assert code == 0, f"child exited {code}\nstdout: {out}\nstderr: {err}"


def _wait_for(path: Path, timeout: int = 10) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return
        time.sleep(0.01)
    pytest.fail(f"timed out waiting for {path}")


@pytest.fixture
def lane(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "lane"
    monkeypatch.setenv(budget.LOCK_DIR, str(directory))
    monkeypatch.delenv(budget.OWNER, raising=False)
    return directory


@pytest.fixture
def spawn(lane: Path, tmp_path: Path) -> Iterator[Callable[..., Child]]:
    started: list[Child] = []
    counter = [0]

    def start(
        name: str,
        *,
        predicted: float | None = None,
        raw_lock: bool = False,
    ) -> Child:
        counter[0] += 1
        prefix = tmp_path / f"child-{counter[0]}"
        ready = prefix.with_suffix(".ready")
        release = prefix.with_suffix(".release")
        entered = prefix.with_suffix(".entered")
        env = dict(os.environ)
        env[budget.LOCK_DIR] = str(lane)
        env.pop(budget.OWNER, None)
        env.pop("ORCHESTRA_QUEUE_WAIT_DIR", None)
        spec = {
            "name": name,
            "predicted": predicted,
            "raw_lock": raw_lock,
            "ready": str(ready),
            "release": str(release),
            "entered": str(entered),
        }
        process = subprocess.Popen(
            [sys.executable, "-c", _ENTRY_WORKER, json.dumps(spec)],
            cwd=ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        child = Child(process, ready, release, entered)
        started.append(child)
        return child

    yield start
    for child in started:
        child.stop()
    if lane.exists():
        lane.chmod(0o755)


def test_predicted_wait_sums_holder_time_left_and_earlier_waiters(
    spawn: Callable[..., Child],
) -> None:
    holder = spawn("holder", predicted=60.0)
    _wait_for(holder.entered)
    first = spawn("first", predicted=7.0)
    _wait_for(first.ready)
    second = spawn("second", predicted=11.0)
    _wait_for(second.ready)

    wait = budget.predicted_wait()

    assert 73.0 <= wait <= 78.5
    assert first.process.poll() is None and second.process.poll() is None
    holder.release()
    first.release()
    second.release()
    for child in (holder, first, second):
        child.finish()
    assert budget.predicted_wait() == 0.0


def test_dead_holder_entry_counts_zero_and_new_holder_starts(
    spawn: Callable[..., Child],
) -> None:
    holder = spawn("holder", predicted=30.0)
    _wait_for(holder.entered)
    assert 25.0 <= budget.predicted_wait() <= 31.0

    holder.process.kill()
    holder.process.wait(timeout=5)

    assert budget.predicted_wait() == 0.0
    replacement = spawn("replacement", predicted=2.0)
    _wait_for(replacement.entered)
    assert 0.0 < budget.predicted_wait() <= 2.5
    replacement.release()
    replacement.finish()
    assert budget.predicted_wait() == 0.0


def test_overdue_holder_counts_ten_percent_of_its_held_time(
    spawn: Callable[..., Child],
) -> None:
    holder = spawn("overdue", predicted=0.15)
    _wait_for(holder.entered)
    time.sleep(0.6)

    wait = budget.predicted_wait()

    assert 0.03 <= wait <= 0.4
    holder.release()
    holder.finish()


def test_entry_without_prediction_uses_recent_hold_time(
    spawn: Callable[..., Child],
) -> None:
    first = spawn("recent", predicted=None)
    _wait_for(first.entered)
    time.sleep(0.4)
    first.release()
    first.finish()

    holder = spawn("recent", predicted=10.0)
    _wait_for(holder.entered)
    waiter = spawn("recent", predicted=None)
    _wait_for(waiter.ready)

    wait = budget.predicted_wait()

    assert 9.0 <= wait <= 12.0
    holder.release()
    waiter.release()
    holder.finish()
    waiter.finish()


def test_entry_without_prediction_or_history_uses_default_hold(
    spawn: Callable[..., Child],
) -> None:
    holder = spawn("known", predicted=10.0)
    _wait_for(holder.entered)
    waiter = spawn("unknown")

    _wait_for(waiter.ready)

    assert 125.0 <= budget.predicted_wait() <= 132.0
    holder.release()
    waiter.release()
    holder.finish()
    waiter.finish()


def test_locked_slot_without_an_entry_counts_as_default_holder(
    spawn: Callable[..., Child],
) -> None:
    raw = spawn("raw", raw_lock=True)
    _wait_for(raw.ready)

    assert budget.predicted_wait() == pytest.approx(120.0)
    raw.release()
    raw.finish()
    assert budget.predicted_wait() == 0.0


def test_read_only_lane_never_delays_or_fails_a_run(
    lane: Path, spawn: Callable[..., Child]
) -> None:
    lane.mkdir(parents=True, exist_ok=True)
    lane.chmod(0o555)
    holder = spawn("readonly", predicted=5.0)
    _wait_for(holder.entered, timeout=5)

    assert budget.predicted_wait() == pytest.approx(120.0)
    assert list(lane.iterdir()) == []
    holder.release()
    holder.finish()


def test_unreadable_entry_never_stops_a_run_or_the_forecast(
    lane: Path, spawn: Callable[..., Child]
) -> None:
    holder = spawn("unreadable", predicted=30.0)
    _wait_for(holder.entered)
    entries = [path for path in lane.glob("entry-*") if path.is_dir()]
    assert len(entries) == 1
    (entries[0] / "entry.json").chmod(0o000)

    assert budget.predicted_wait() == pytest.approx(120.0)
    holder.release()
    holder.finish()


def test_forecast_takes_no_lock_on_the_lane(lane: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    lane.mkdir(parents=True)
    assert budget.predicted_wait() == 0.0

    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("the forecast took a lock")

    monkeypatch.setattr("orchestra.tools.queue_wait.fcntl.flock", forbidden)
    assert budget.predicted_wait() == 0.0
