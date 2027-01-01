from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

import pytest
from canon_support import make_project, seed_effort

from orchestra import cli
from orchestra.canon.project import Project
from orchestra.canon.workspace import data_dir
from orchestra.tuner.evidence.levels import build_check_run_payload
from orchestra.tuner.selection.durations import (
    TIMES_FILENAME,
    read_duration_log,
    read_test_times,
)
from orchestra.tuner.selection.durations import (
    TestTimes as Times,
)

PLAIN_LOG = """\
============================= test session starts ==============================
2 workers [12 items]
...
============================== slowest durations ===============================
0.10s setup    tests/test_a.py::test_one
1.20s call     tests/test_a.py::test_one
0.05s teardown tests/test_a.py::test_one
0.30s call     tests/test_b.py::TestB::test_two
0.15s teardown tests/test_b.py::TestB::test_two
"""

GITHUB_LOG = """\
checks\tRun tests\t2027-01-01T00:00:00.0000000Z 2 workers [12 items]
checks\tRun tests\t2027-01-01T00:00:00.0000000Z 0.10s setup    tests/test_a.py::test_one
checks\tRun tests\t2027-01-01T00:00:00.0000000Z 1.20s call     tests/test_a.py::test_one
checks\tRun tests\t2027-01-01T00:00:00.0000000Z 0.05s teardown tests/test_a.py::test_one
checks\tRun tests\t2027-01-01T00:00:00.0000000Z 0.30s call     tests/test_b.py::TestB::test_two
checks\tRun tests\t2027-01-01T00:00:00.0000000Z 0.15s teardown tests/test_b.py::TestB::test_two
"""


def _check_run(
    project: Project,
    *,
    result: Literal["pass", "fail", "blocked", "insufficient", "skip"],
    duration: float,
    files: list[str],
    reused_from: str | None = None,
    check: str = "test-impacted",
    workers: int | None = 2,
) -> None:
    payload = build_check_run_payload(
        subject="p1",
        check=check,
        kind="dynamic",
        trigger="task-close",
        levels=("task",),
        revision="a" * 40,
        result=result,
        effort="alpha",
        phase="p1",
        duration_s=duration,
        reused_from=reused_from,
    )
    body: dict[str, object] = {"files": files}
    if workers is not None:
        body["workers"] = workers
    project.create(
        record_type="tuner:check-run",
        subject="p1",
        payload=payload,
        body=json.dumps(body),
    )


def _seed(
    root: Path,
    log: Path,
    capsys: pytest.CaptureFixture[str],
) -> tuple[int, dict[str, object], str]:
    code = cli.main(
        [
            "test-times",
            "seed",
            "--cwd",
            str(root),
            "--store",
            str(root / ".canon"),
            "--log",
            str(log),
        ]
    )
    out, err = capsys.readouterr()
    document = json.loads(out) if out.strip() else {}
    return code, document, err


@pytest.mark.parametrize("log_text", [PLAIN_LOG, GITHUB_LOG], ids=["plain", "github"])
def test_seed_stores_ci_seconds_from_either_log_format(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], log_text: str
) -> None:
    root = tmp_path / "repo"
    project = make_project(root)
    times_path = data_dir(project) / TIMES_FILENAME
    times_path.write_text(
        json.dumps(
            {
                "schema_version": 1,
                "local": {"tests/test_a.py": 9.0},
                "ci": {"tests/test_other.py": 3.0},
                "speed_samples": [1.5],
            }
        ),
        encoding="utf-8",
    )
    log = tmp_path / "ci.log"
    log.write_text(log_text, encoding="utf-8")

    code, report, err = _seed(root, log, capsys)

    assert code == 0, err
    assert report["op"] == "test-times-seed"
    assert report["path"] == str(times_path)
    assert report["files"] == 2
    stored = read_test_times(times_path)
    assert stored.ci == pytest.approx(
        {
            "tests/test_a.py": 1.35,
            "tests/test_b.py": 0.45,
            "tests/test_other.py": 3.0,
        }
    )
    assert stored.local == {"tests/test_a.py": 9.0}
    assert stored.speed_samples == ()
    assert stored.machine_speed == 1.0


def test_seed_is_deterministic_for_the_same_input(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    project = make_project(root)
    log = tmp_path / "ci.log"
    log.write_text(PLAIN_LOG, encoding="utf-8")

    assert _seed(root, log, capsys)[0] == 0
    times_path = data_dir(project) / TIMES_FILENAME
    first = times_path.read_bytes()
    assert _seed(root, log, capsys)[0] == 0

    assert times_path.read_bytes() == first


def test_seed_records_speed_samples_from_passed_non_reused_impacted_runs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "repo"
    project = make_project(root)
    seed_effort(project)
    _check_run(
        project,
        result="pass",
        duration=5.0,
        files=["tests/test_a.py", "tests/test_b.py"],
    )
    _check_run(
        project,
        result="pass",
        duration=8.0,
        files=["tests/test_a.py", "tests/test_b.py"],
    )
    _check_run(
        project,
        result="pass",
        duration=90.0,
        files=["tests/test_a.py"],
        reused_from="rec-reused",
    )
    _check_run(project, result="fail", duration=90.0, files=["tests/test_a.py"])
    _check_run(
        project,
        result="pass",
        duration=90.0,
        files=["tests/test_a.py"],
        check="test-canon",
    )
    log = tmp_path / "ci.log"
    log.write_text(PLAIN_LOG, encoding="utf-8")

    code, report, err = _seed(root, log, capsys)

    assert code == 0, err
    times_path = data_dir(project) / TIMES_FILENAME
    stored = read_test_times(times_path)
    assert stored.ci["tests/test_a.py"] == pytest.approx(1.35)
    assert stored.ci["tests/test_b.py"] == pytest.approx(0.45)
    unscaled = (stored.ci["tests/test_a.py"] + stored.ci["tests/test_b.py"]) / 2
    assert stored.speed_samples == pytest.approx((5.0 / unscaled, 8.0 / unscaled))
    assert stored.machine_speed == pytest.approx(6.5 / unscaled)
    assert report["speed"] == pytest.approx(6.5 / unscaled)


@pytest.mark.parametrize(
    "log_text",
    [None, "============================= test session starts ==============================\n"],
    ids=["missing", "no-duration-line"],
)
def test_seed_failure_names_the_log_and_keeps_the_times_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    log_text: str | None,
) -> None:
    root = tmp_path / "repo"
    project = make_project(root)
    times_path = data_dir(project) / TIMES_FILENAME
    original = json.dumps(
        {
            "schema_version": 1,
            "local": {"tests/test_keep.py": 4.0},
            "ci": {},
            "speed_samples": [],
        }
    )
    times_path.write_text(original, encoding="utf-8")
    log = tmp_path / "missing.log" if log_text is None else tmp_path / "empty.log"
    if log_text is not None:
        log.write_text(log_text, encoding="utf-8")

    code, _report, err = _seed(root, log, capsys)

    assert code != 0
    assert str(log) in err
    assert times_path.read_text(encoding="utf-8") == original


def test_log_reader_rejects_an_empty_log_with_its_path(tmp_path: Path) -> None:
    path = tmp_path / "empty.log"
    path.write_text("nothing here\n", encoding="utf-8")

    with pytest.raises(ValueError, match=str(path)):
        read_duration_log(path)


def test_seed_keeps_test_times_parseable_without_check_runs(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    project = make_project(root)
    log_path = tmp_path / "ci.log"
    log_path.write_text(PLAIN_LOG, encoding="utf-8")

    from orchestra.tuner.selection.durations import seed_test_times

    stored = seed_test_times(data_dir(project) / TIMES_FILENAME, read_duration_log(log_path), [])

    assert isinstance(stored, Times)
    assert stored.ci == pytest.approx({"tests/test_a.py": 1.35, "tests/test_b.py": 0.45})
