from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from orchestra.tuner.selection.durations import (
    DEFAULT_SECONDS,
    REMOTE_FACTOR,
    TIMES_FILENAME,
    estimate_seconds,
    junit_node_id,
    parse_duration_log,
    read_test_times,
    record_junit_reports,
    record_junit_text_reports,
)
from orchestra.tuner.selection.durations import (
    TestTimes as Times,
)
from orchestra.tuner.selection.durations import (
    TestTimesError as TimesError,
)


def _report(path: Path, cases: list[tuple[str, str, float]]) -> Path:
    body = "".join(
        f'<testcase classname="{classname}" name="{name}" time="{seconds}"/>'
        for classname, name, seconds in cases
    )
    path.write_text(f"<testsuite>{body}</testsuite>", encoding="utf-8")
    return path


_WRITER = r"""
import sys, time
from pathlib import Path
from orchestra.tuner.selection.durations import record_junit_reports
times = Path(sys.argv[1])
report = Path(sys.argv[2])
barrier = Path(sys.argv[3])
prefix = sys.argv[4]
rounds = int(sys.argv[5])
other = "b" if prefix == "a" else "a"
for index in range(rounds):
    classname = f"tests.test_{prefix}_{index}"
    report.write_text(
        f'<testsuite><testcase classname="{classname}" name="test" time="{index + 1}"/></testsuite>',
        encoding="utf-8",
    )
    (barrier / f"{index}-{prefix}").touch()
    while not (barrier / f"{index}-{other}").exists():
        time.sleep(0.001)
    record_junit_reports(times, [(report, [f"tests/test_{prefix}_{index}.py"])])
"""


def test_missing_file_has_defaults_and_no_speed_sample(tmp_path: Path) -> None:
    path = tmp_path / TIMES_FILENAME

    times = read_test_times(path)

    assert times == Times({}, {})
    assert times.machine_speed == 1.0
    assert times.seconds_for(["tests/test_unknown.py"]) == DEFAULT_SECONDS
    assert estimate_seconds(path, ["tests/test_unknown.py"]) == DEFAULT_SECONDS


def test_estimate_prefers_local_then_ci_then_default(tmp_path: Path) -> None:
    path = tmp_path / TIMES_FILENAME
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "local": {"tests/test_a.py": 2.0, "tests/test_b.py": 9.0},
                "ci": {
                    "tests/test_a.py": 5.0,
                    "tests/test_b.py": 4.0,
                    "tests/test_c.py": 7.0,
                },
                "speed_samples": [1.5, 2.5, 2.0],
            }
        ),
        encoding="utf-8",
    )

    times = read_test_times(path)

    assert times.seconds_of("tests/test_a.py") == 2.0
    assert times.seconds_of("tests/test_b.py") == 9.0
    assert times.seconds_of("tests/test_c.py") == 7.0
    assert times.seconds_of("tests/test_unknown.py") == 1.0
    assert (
        times.seconds_for(["tests/test_a.py", "tests/test_c.py", "tests/test_unknown.py"]) == 10.0
    )
    assert times.machine_speed == 2.0


def test_speed_is_median_of_the_last_twenty_samples(tmp_path: Path) -> None:
    path = tmp_path / TIMES_FILENAME
    path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "local": {},
                "ci": {},
                "speed_samples": [99.0, *range(1, 21)],
            }
        ),
        encoding="utf-8",
    )

    assert read_test_times(path).machine_speed == 10.5


def test_local_junit_update_replaces_local_seconds_and_keeps_ci(tmp_path: Path) -> None:
    times_path = tmp_path / TIMES_FILENAME
    times_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "local": {"tests/test_app.py": 99.0, "tests/test_old.py": 3.0},
                "ci": {"tests/test_app.py": 8.0},
                "speed_samples": [],
            }
        ),
        encoding="utf-8",
    )
    report = _report(
        tmp_path / "report.xml",
        [
            ("tests.test_app", "test_one", 1.25),
            ("tests.test_app.TestApp", "test_two", 2.5),
            ("tests.test_app", "test_one", 0.25),
        ],
    )

    updated = record_junit_reports(times_path, [(report, ["tests/test_app.py"])])

    assert updated.local == {"tests/test_app.py": 4.0, "tests/test_old.py": 3.0}
    assert updated.ci == {"tests/test_app.py": 8.0}
    assert read_test_times(times_path).local["tests/test_app.py"] == 4.0


def test_remote_seconds_prefer_ci_when_not_below_local_then_scale_local_then_default() -> None:
    times = Times(
        local={"tests/ci_high.py": 10.0, "tests/ci_low.py": 10.0, "tests/local.py": 4.0},
        ci={
            "tests/ci_high.py": 12.0,
            "tests/ci_low.py": 5.0,
            "tests/only_ci.py": 7.0,
        },
    )

    assert times.remote_seconds_of("tests/ci_high.py") == 12.0
    assert times.remote_seconds_of("tests/ci_low.py") == REMOTE_FACTOR * 10.0
    assert times.remote_seconds_of("tests/local.py") == REMOTE_FACTOR * 4.0
    assert times.remote_seconds_of("tests/only_ci.py") == 7.0
    assert times.remote_seconds_of("tests/unknown.py") == DEFAULT_SECONDS
    assert times.remote_seconds_for(["tests/ci_high.py", "tests/unknown.py"]) == 13.0


def test_ci_junit_update_replaces_ci_seconds_and_keeps_local_and_speed(tmp_path: Path) -> None:
    times_path = tmp_path / TIMES_FILENAME
    times_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "local": {"tests/test_app.py": 9.0},
                "ci": {"tests/test_old.py": 3.0},
                "speed_samples": [1.5],
            }
        ),
        encoding="utf-8",
    )
    text = (
        "<testsuites>"
        '<testsuite><testcase classname="tests.test_app" name="test_one" time="2.5"/>'
        "</testsuite>"
        '<testsuite><testcase classname="tests.test_other" name="test_two" time="1.5"/>'
        "</testsuite></testsuites>"
    )

    updated = record_junit_text_reports(
        times_path,
        [(text, ["tests/test_app.py", "tests/test_other.py"])],
        target="ci",
    )

    assert updated.local == {"tests/test_app.py": 9.0}
    assert updated.ci == {
        "tests/test_old.py": 3.0,
        "tests/test_app.py": 2.5,
        "tests/test_other.py": 1.5,
    }
    assert updated.speed_samples == (1.5,)
    assert read_test_times(times_path) == updated


def test_junit_node_id_matches_the_impacted_rule() -> None:
    assert junit_node_id("tests.test_app.TestApp", "test_two", ["tests/test_app.py"]) == (
        "tests/test_app.py::TestApp::test_two"
    )
    assert junit_node_id("pkg.test_other", "test_x", ["tests/test_app.py"]) == (
        "pkg.test_other::test_x"
    )


def test_two_processes_updating_at_once_lose_no_entry(tmp_path: Path) -> None:
    times_path = tmp_path / TIMES_FILENAME
    barrier_dir = tmp_path / "barrier"
    barrier_dir.mkdir()
    rounds = 12
    processes = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                _WRITER,
                str(times_path),
                str(tmp_path / "report-a.xml"),
                str(barrier_dir),
                "a",
                str(rounds),
            ],
            cwd=Path(__file__).resolve().parents[2],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ),
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                _WRITER,
                str(times_path),
                str(tmp_path / "report-b.xml"),
                str(barrier_dir),
                "b",
                str(rounds),
            ],
            cwd=Path(__file__).resolve().parents[2],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        ),
    ]
    for process in processes:
        _out, err = process.communicate(timeout=20)
        assert process.returncode == 0, err

    local = read_test_times(times_path).local
    expected = {f"tests/test_a_{index}.py" for index in range(rounds)} | {
        f"tests/test_b_{index}.py" for index in range(rounds)
    }
    assert set(local) == expected


@pytest.mark.parametrize(
    "text",
    [
        "{",
        json.dumps({"schema_version": 2, "local": {}, "ci": {}, "speed_samples": []}),
        json.dumps({"schema_version": 1, "local": [], "ci": {}, "speed_samples": []}),
        json.dumps(
            {"schema_version": 1, "local": {"tests/a.py": -1}, "ci": {}, "speed_samples": []}
        ),
        json.dumps({"schema_version": 1, "local": {}, "ci": {}, "speed_samples": [0]}),
    ],
    ids=["json", "version", "local", "negative", "zero-speed"],
)
def test_malformed_times_file_names_the_file(tmp_path: Path, text: str) -> None:
    path = tmp_path / TIMES_FILENAME
    path.write_text(text, encoding="utf-8")

    with pytest.raises(TimesError) as raised:
        estimate_seconds(path, ["tests/test_app.py"])

    assert str(path) in str(raised.value)


def test_log_parser_accepts_plain_and_github_output() -> None:
    plain = (
        "============================= test session starts ==============================\n"
        "2 workers [4 items]\n"
        "0.10s setup    tests/test_app.py::test_one\n"
        "1.25s call     tests/test_app.py::test_one\n"
        "0.05s teardown tests/test_app.py::test_one\n"
        "0.40s call     tests/test_other.py::TestOther::test_two\n"
    )
    github = (
        "checks\tRun tests\t2027-01-01T00:00:00.0000000Z "
        "0.10s setup    tests/test_app.py::test_one\n"
        "checks\tRun tests\t2027-01-01T00:00:00.0000000Z "
        "1.25s call     tests/test_app.py::test_one\n"
        "checks\tRun tests\t2027-01-01T00:00:00.0000000Z "
        "0.05s teardown tests/test_app.py::test_one\n"
        "checks\tRun tests\t2027-01-01T00:00:00.0000000Z "
        "0.40s call     tests/test_other.py::TestOther::test_two\n"
        "\x1b[32m4 workers [20 items]\x1b[0m\n"
    )

    plain_log = parse_duration_log(plain)
    github_log = parse_duration_log(github)

    assert plain_log.files == pytest.approx({"tests/test_app.py": 1.4, "tests/test_other.py": 0.4})
    assert github_log.files == plain_log.files
    assert plain_log.workers == 2
    assert github_log.workers == 4
