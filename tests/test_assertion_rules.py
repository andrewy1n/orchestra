from __future__ import annotations

from pathlib import Path

import pytest

from tests.semgrep_run import fires


def test_loose_raises_tuple_fires_on_tuple_and_not_on_single_type(tmp_path: Path) -> None:
    seeded = (
        "import pytest\n\n\n"
        "def test_x() -> None:\n"
        "    with pytest.raises((ValueError, KeyError)):\n"
        "        pass\n"
    )
    clean = (
        "import pytest\n\n\n"
        "def test_x() -> None:\n"
        "    with pytest.raises(ValueError):\n"
        "        pass\n"
    )
    assert fires("orchestra.loose-raises-tuple", seeded, tmp_path)
    assert not fires("orchestra.loose-raises-tuple", clean, tmp_path)


@pytest.mark.parametrize(
    "condition",
    [
        "r.returncode in (0, 1)",
        "r.returncode in [0, 1]",
        "r.returncode in {0, 1}",
        "r.returncode == 0 or r.returncode == 1",
    ],
)
def test_loose_exit_code_fires_on_multiple_accepted_codes(condition: str, tmp_path: Path) -> None:
    seeded = f"def test_x(r) -> None:\n    assert {condition}\n"
    assert fires("orchestra.loose-exit-code", seeded, tmp_path)


def test_loose_exit_code_does_not_fire_on_single_code(tmp_path: Path) -> None:
    clean = "def test_x(r) -> None:\n    assert r.returncode == 0\n"
    assert not fires("orchestra.loose-exit-code", clean, tmp_path)


def test_getsource_in_test_fires_on_assert_and_not_without_it(tmp_path: Path) -> None:
    seeded = (
        'import inspect\n\n\ndef test_x(mod) -> None:\n    assert "foo" in inspect.getsource(mod)\n'
    )
    clean = "def test_x(mod) -> None:\n    assert mod.foo() == 1\n"
    assert fires("orchestra.getsource-in-test", seeded, tmp_path)
    assert not fires("orchestra.getsource-in-test", clean, tmp_path)


@pytest.mark.parametrize("clock", ["perf_counter", "monotonic", "time"])
def test_elapsed_time_assertion_fires_on_clock_difference(clock: str, tmp_path: Path) -> None:
    seeded = (
        "import time\n\n\n"
        "def test_x() -> None:\n"
        f"    start = time.{clock}()\n"
        f"    elapsed = time.{clock}() - start\n"
        "    assert elapsed < 0.5\n"
    )
    assert fires("orchestra.elapsed-time-assertion", seeded, tmp_path)


def test_elapsed_time_assertion_does_not_fire_without_timing(tmp_path: Path) -> None:
    clean = "def test_x() -> None:\n    total = 1 + 1\n    assert total == 2\n"
    assert not fires("orchestra.elapsed-time-assertion", clean, tmp_path)


@pytest.mark.parametrize(
    "assertion",
    [
        "assert row.elapsed_seconds == 6 * 3600",
        "assert result.duration_ms == 5",
        'assert report["duration"] == 3',
    ],
)
def test_elapsed_time_field_checks_do_not_fire(assertion: str, tmp_path: Path) -> None:
    clean = f"def test_x(row, result, report) -> None:\n    {assertion}\n"
    assert not fires("orchestra.elapsed-time-assertion", clean, tmp_path)


@pytest.mark.parametrize(
    "body",
    [
        "    start = time.perf_counter()\n    assert time.perf_counter() - start < 0.5\n",
        "    start = time.monotonic()\n    elapsed = time.monotonic() - start\n    assert elapsed < 0.5\n",
        "    t0 = time.time()\n    assert time.time() - t0 <= 1\n",
    ],
)
def test_elapsed_time_clock_difference_still_fires(body: str, tmp_path: Path) -> None:
    seeded = f"import time\n\n\ndef test_x() -> None:\n{body}"
    assert fires("orchestra.elapsed-time-assertion", seeded, tmp_path)
