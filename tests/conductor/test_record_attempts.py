from __future__ import annotations

import json
import os
import signal
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from test_record_checks import PHASE, _config_text, _seed
from test_runner_base import _branch_with, _config, _init

from orchestra.canon.project_config import ProjectConfig
from orchestra.conductor.verification.analyze_technique import AnalyzeTechnique
from orchestra.conductor.verification.levels import run_trigger, worker
from orchestra.conductor.verification.levels.runner import CheckOutcome
from orchestra.tools import run_subprocess
from orchestra.tuner.plugins.api import PluginContext
from orchestra.tuner.plugins.technique import TechniqueResult

TRIGGER = "plan-approve"
TIMEOUT_SECONDS = 1
HANG_SECONDS = 30

Step = Callable[[], None]


@pytest.fixture
def release() -> Iterator[threading.Event]:
    event = threading.Event()
    yield event
    event.set()


def _record_config(root: Path, retries: int) -> None:
    text = _config_text(TRIGGER).replace(
        'plugin = "analyze"\n',
        f'plugin = "analyze"\ntimeout = {TIMEOUT_SECONDS}\nretries = {retries}\n',
    )
    (root / "orchestra.toml").write_text(text, encoding="utf-8")


def _script(monkeypatch: pytest.MonkeyPatch, *steps: Step) -> list[int]:
    made: list[int] = []
    original = AnalyzeTechnique.run

    def scripted(
        self: AnalyzeTechnique, config: ProjectConfig, context: PluginContext
    ) -> TechniqueResult:
        made.append(len(made) + 1)
        steps[len(made) - 1]()
        return original(self, config, context)

    monkeypatch.setattr(AnalyzeTechnique, "run", scripted)
    return made


def _answer() -> None:
    return None


def _hang(release: threading.Event) -> Step:
    def step() -> None:
        release.wait(HANG_SECONDS)

    return step


def _raise() -> None:
    raise RuntimeError("analysis exploded")


def _stop() -> None:
    raise SystemExit


def _check(root: Path, retries: int) -> CheckOutcome:
    records = _seed(root)
    _record_config(root, retries)
    (outcome,) = run_trigger(
        root, TRIGGER, "rev1", base=None, phase=PHASE, records=records
    ).outcomes
    return outcome


def test_record_attempt_after_an_over_time_attempt_can_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, release: threading.Event
) -> None:
    made = _script(monkeypatch, _hang(release), _answer)

    outcome = _check(tmp_path, retries=1)

    assert (outcome.status, outcome.timed_out, outcome.exit_code) == ("pass", False, None)
    assert (made, outcome.attempts, outcome.flaky) == ([1, 2], 2, True)


def test_record_attempt_timeout_applies_to_every_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, release: threading.Event
) -> None:
    made = _script(monkeypatch, _hang(release), _hang(release), _hang(release))

    outcome = _check(tmp_path, retries=2)

    assert (outcome.status, outcome.timed_out, outcome.exit_code) == ("timeout", True, 124)
    assert (made, outcome.attempts, outcome.flaky) == ([1, 2, 3], 3, False)
    assert 3 * TIMEOUT_SECONDS <= outcome.duration_s < HANG_SECONDS


def test_record_attempt_that_is_over_time_last_reports_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, release: threading.Event
) -> None:
    made = _script(monkeypatch, _raise, _hang(release))

    outcome = _check(tmp_path, retries=1)

    assert (outcome.status, outcome.timed_out, outcome.exit_code) == ("timeout", True, 124)
    assert (made, outcome.attempts, outcome.flaky) == ([1, 2], 2, False)
    assert "analysis exploded" not in outcome.reason


def test_record_attempt_that_raises_after_an_over_time_attempt_reports_the_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, release: threading.Event
) -> None:
    _script(monkeypatch, _hang(release), _raise)

    outcome = _check(tmp_path, retries=1)

    assert (outcome.status, outcome.timed_out) == ("fail", False)
    assert outcome.reason == "record check failed: RuntimeError: analysis exploded"
    assert (outcome.attempts, outcome.flaky) == (2, False)


def test_record_attempt_that_stops_without_a_result_keeps_attempt_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    made = _script(monkeypatch, _stop, _stop)

    outcome = _check(tmp_path, retries=1)

    assert (outcome.status, outcome.timed_out) == ("fail", False)
    assert outcome.reason == "record check stopped without a result"
    assert (made, outcome.attempts, outcome.flaky) == ([1, 2], 2, False)


HUNG_PROCESS = """
import sys
import threading
from pathlib import Path

from test_record_attempts import _check

from orchestra.conductor.verification.analyze_technique import AnalyzeTechnique

AnalyzeTechnique.run = lambda self, config, context: threading.Event().wait()
outcome = _check(Path(sys.argv[1]), retries=1)
print(outcome.status, outcome.attempts)
"""


def test_record_attempt_that_never_returns_does_not_block_process_exit(tmp_path: Path) -> None:
    here = Path(__file__).resolve().parent
    paths = (str(here), str(here.parent), os.environ.get("PYTHONPATH", ""))
    finished = run_subprocess(
        [sys.executable, "-c", HUNG_PROCESS, str(tmp_path)],
        cwd=tmp_path,
        input=None,
        timeout=HANG_SECONDS,
        capture_output=True,
        text=True,
        check=False,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(p for p in paths if p)},
    )

    assert finished.returncode == 0, finished.stderr
    assert finished.stdout.split() == ["timeout", "2"]


def test_worker_treats_a_request_without_a_store_key_as_no_store(tmp_path: Path) -> None:
    _init(tmp_path, "main", {"seed.txt": "seed"})
    _config(tmp_path, "true", "phase-verify")
    _branch_with(tmp_path, {"a.py": "x"}, [])
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    request = {
        "run_id": "r1",
        "root": str(tmp_path),
        "trigger": "phase-verify",
        "revision": "rev1",
        "base": "main",
    }
    (run_dir / "request.json").write_text(json.dumps(request), encoding="utf-8")
    read_end, write_end = os.pipe()
    handler = signal.getsignal(signal.SIGTERM)
    try:
        worker.run(run_dir, write_end)
    finally:
        signal.signal(signal.SIGTERM, handler)
        os.close(read_end)

    result = json.loads((run_dir / "result.json").read_text(encoding="utf-8"))
    log = run_dir / "worker.log"
    assert result["reason"] == "completed", log.read_text() if log.exists() else ""
    assert [item["status"] for item in result["results"]] == ["pass"]
