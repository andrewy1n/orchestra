from __future__ import annotations

import json
import os
import signal
import sys
import time
from pathlib import Path
from types import FrameType
from typing import TypeGuard

from orchestra.canon.types import JsonObject
from orchestra.conductor.verification.levels.cache_lookup import store_cache_lookup
from orchestra.conductor.verification.levels.progress import watch_checks
from orchestra.conductor.verification.levels.quarantine import read_quarantined
from orchestra.conductor.verification.levels.runner import (
    CheckOutcome,
    LevelTiming,
    run_trigger,
)


class _Cancelled(BaseException):
    pass


def outcome_to_json(outcome: CheckOutcome) -> JsonObject:
    value: JsonObject = {
        "check_id": outcome.check_id,
        "status": outcome.status,
        "gate": outcome.gate,
        "levels": list(outcome.levels),
        "exit_code": outcome.exit_code,
        "duration_s": outcome.duration_s,
        "timed_out": outcome.timed_out,
        "reason": outcome.reason,
    }
    if outcome.execution_digest is not None:
        value["execution_digest"] = outcome.execution_digest
        value["scope_digest"] = outcome.scope_digest
    if outcome.reused_from is not None:
        value["reused_from"] = outcome.reused_from
    if outcome.new_findings is not None:
        value["new_findings"] = outcome.new_findings
        value["new_fingerprints"] = list(outcome.new_fingerprints)
        value["stale_baseline"] = list(outcome.stale_baseline)
    if outcome.queue_s or outcome.runner is not None:
        value["queue_s"] = outcome.queue_s
    if outcome.owner is not None:
        value["owner"] = outcome.owner
    if outcome.runner is not None:
        value["runner"] = outcome.runner
    if outcome.predicted_queue_s is not None:
        value["predicted_queue_s"] = outcome.predicted_queue_s
    if outcome.predicted_run_s is not None:
        value["predicted_run_s"] = outcome.predicted_run_s
    if outcome.run_s is not None:
        value["run_s"] = outcome.run_s
    if outcome.failing_node_ids:
        value["failing_node_ids"] = list(outcome.failing_node_ids)
    if outcome.replay_revision is not None:
        value["replay_revision"] = outcome.replay_revision
    if outcome.refreshed:
        value["refreshed"] = True
    if outcome.attempts is not None:
        value["attempts"] = outcome.attempts
        value["flaky"] = outcome.flaky
    return value


def _with_body(outcome: CheckOutcome) -> JsonObject:
    value = outcome_to_json(outcome)
    if outcome.output_tail:
        value["body"] = outcome.output_tail
    return value


def timing_to_json(timing: LevelTiming) -> JsonObject:
    return {
        "name": timing.name,
        "duration_s": timing.duration_s,
        "budget_s": timing.budget_s,
        "over_budget": timing.over_budget,
    }


def write_json(path: Path, value: JsonObject) -> None:
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")
    os.replace(temporary, path)


def _raise_cancelled(signum: int, frame: FrameType | None) -> None:
    raise _Cancelled


def _is_object_list(value: object) -> TypeGuard[list[object]]:
    return isinstance(value, list)


def _only_checks(value: object) -> tuple[str, ...] | None:
    if value is None:
        return None
    if not _is_object_list(value):
        raise ValueError("only_checks must be a list of check names")
    names: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item:
            raise ValueError("only_checks must be a list of check names")
        names.append(item)
    return tuple(names)


def run(run_dir: Path, lifecycle_fd: int) -> int:
    def queued(check: str | None) -> None:
        state: JsonObject = {"worker_pid": os.getpid()}
        if check is not None:
            state["queued_check"] = check
        write_json(run_dir / "ready.json", state)

    request = json.loads((run_dir / "request.json").read_text(encoding="utf-8"))
    outcomes: list[CheckOutcome] = []
    timings: list[LevelTiming] = []
    reason = "crashed"
    started = time.monotonic()
    signal.signal(signal.SIGTERM, _raise_cancelled)
    try:
        queued(None)
        store = request.get("store")
        quarantined = read_quarantined(Path(request["root"]), Path(store) if store else None)
        phase = request.get("phase")
        lookup = (
            store_cache_lookup(
                Path(request["root"]),
                Path(store) if store else None,
                phase,
                request["trigger"],
            )
            if isinstance(phase, str)
            else None
        )
        finished = run_trigger(
            Path(request["root"]),
            request["trigger"],
            request["revision"],
            base=request["base"],
            on_outcome=outcomes.append,
            on_queue=queued,
            quarantined=quarantined,
            kind=request["kind"],
            domain=request["domain"],
            phase=phase if isinstance(phase, str) else None,
            cache_lookup=lookup,
            only_checks=_only_checks(request.get("only_checks")),
            watch=(
                watch_checks(
                    Path(request["root"]),
                    phase,
                    trigger=request["trigger"],
                    scope=phase,
                    revision=request["revision"],
                )
                if isinstance(phase, str)
                else None
            ),
        )
        timings = list(finished.levels)
        reason = "completed"
    except _Cancelled:
        reason = "cancelled"
    except Exception as error:  # noqa: BLE001 -- written to worker.log
        with (run_dir / "worker.log").open("a", encoding="utf-8") as log:
            log.write(f"{type(error).__name__}: {error}\n")
    finally:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        write_json(
            run_dir / "result.json",
            {
                "run_id": request["run_id"],
                "reason": reason,
                "duration_s": time.monotonic() - started,
                "results": [_with_body(o) for o in outcomes],
                "levels": [timing_to_json(t) for t in timings],
            },
        )
        os.close(lifecycle_fd)
    return 0


def main() -> int:
    if len(sys.argv) != 3:
        return 2
    return run(Path(sys.argv[1]), int(sys.argv[2]))


if __name__ == "__main__":
    raise SystemExit(main())
