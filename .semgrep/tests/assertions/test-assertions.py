# ruff: noqa: ERA001

import inspect
import time
from inspect import getsource

import pytest


def raises_cases() -> None:
    # ruleid: orchestra.loose-raises-tuple
    with pytest.raises((ValueError, KeyError)):
        pass
    # ruleid: orchestra.loose-raises-tuple
    with pytest.raises((ValueError, KeyError), match="x"):
        pass
    # ok: orchestra.loose-raises-tuple
    with pytest.raises(ValueError):
        pass
    # ok: orchestra.loose-raises-tuple
    with pytest.raises(ValueError, match="x"):
        pass


def exit_code_cases(r: object) -> None:
    # ruleid: orchestra.loose-exit-code
    assert r.returncode in (0, 1)
    # ruleid: orchestra.loose-exit-code
    assert r.returncode in [0, 1]
    # ruleid: orchestra.loose-exit-code
    assert r.returncode in {0, 1}
    # ruleid: orchestra.loose-exit-code
    assert r.returncode == 0 or r.returncode == 1
    # ruleid: orchestra.loose-exit-code
    assert r.exit_code in (0, 2)
    # ok: orchestra.loose-exit-code
    assert r.returncode == 0
    # ok: orchestra.loose-exit-code
    assert r.returncode in (0,)
    # ok: orchestra.loose-exit-code
    assert r.stdout == "a" or r.stdout == "b"


def getsource_cases(mod: object) -> None:
    # ruleid: orchestra.getsource-in-test
    assert "foo" in inspect.getsource(mod)
    # ruleid: orchestra.getsource-in-test
    assert "foo" in inspect.getsourcelines(mod)[0]
    # ruleid: orchestra.getsource-in-test
    assert "foo" in getsource(mod)
    # ok: orchestra.getsource-in-test
    assert inspect.signature(mod).parameters
    # ok: orchestra.getsource-in-test
    assert mod.foo() == 1


def elapsed_cases(row: object, result: object, report: dict) -> None:
    start = time.perf_counter()
    elapsed = time.perf_counter() - start
    # ruleid: orchestra.elapsed-time-assertion
    assert elapsed < 0.5
    # ruleid: orchestra.elapsed-time-assertion
    assert time.perf_counter() - start < 0.5
    # ruleid: orchestra.elapsed-time-assertion
    assert time.monotonic() - start < 1
    # ruleid: orchestra.elapsed-time-assertion
    assert time.time() - start <= 2
    duration = time.monotonic() - start
    # ruleid: orchestra.elapsed-time-assertion
    assert duration < 5
    # ruleid: orchestra.elapsed-time-assertion
    assert 5 > duration  # noqa: SIM300
    # ruleid: orchestra.elapsed-time-assertion
    assert 1 > time.perf_counter() - start  # noqa: SIM300
    # ok: orchestra.elapsed-time-assertion
    assert row.elapsed_seconds == 6 * 3600
    # ok: orchestra.elapsed-time-assertion
    assert result.duration_ms == 5
    # ok: orchestra.elapsed-time-assertion
    assert report["duration"] == 3
    # ok: orchestra.elapsed-time-assertion
    assert time.perf_counter() - start == 0
    # ok: orchestra.elapsed-time-assertion
    total = 1 + 1
    # ok: orchestra.elapsed-time-assertion
    assert total == 2
    # ok: orchestra.elapsed-time-assertion
    assert time.time() > 0


def wall_clock_elapsed_case() -> None:
    start = time.time()
    elapsed = time.time() - start
    # ruleid: orchestra.elapsed-time-assertion
    assert elapsed < 0.5
