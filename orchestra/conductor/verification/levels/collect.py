"""Write the check-runs of a finished detached run."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.project import NewEvent, Project, Record
from orchestra.canon.types import JsonObject, JsonValue, get_list
from orchestra.conductor.verification.levels import job, quarantine
from orchestra.conductor.verification.levels.records import (
    RESULT_BY_STATUS,
    new_check_run,
    write_check_runs,
)
from orchestra.conductor.verification.levels.runner import AWAITING_INPUT, PASS, SKIP
from orchestra.config.project_config import load_project_config
from orchestra.tuner.catalog.select import select_checks
from orchestra.tuner.evidence.quarantine import QUARANTINE_TYPE


@dataclass(frozen=True)
class Collected:
    results: list[JsonValue]
    records: list[Record]
    awaiting: tuple[str, ...]
    blocked: bool
    pending: bool


def _texts(item: JsonObject, key: str) -> tuple[str, ...]:
    return tuple(str(value) for value in get_list(item, key) or [])


def _optional_number(value: JsonValue) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _collected_gate(item: JsonObject, gates: dict[str, str], quarantined: frozenset[str]) -> str:
    check_id = str(item["check_id"])
    ran_advisory = item["gate"] == "advise" or check_id in quarantined
    return "advise" if ran_advisory and gates.get(check_id) == "advise" else "block"


def collect_run(
    project: Project,
    root: Path,
    run_id: str,
    state: JsonObject,
    *,
    phase: str,
    effort: str,
) -> Collected:
    """Record each result of `state`, a completed poll of `run_id`."""
    request = job.read_request(root, run_id)
    config = load_project_config(root)
    quarantined = quarantine.quarantined_from(root, lambda: project.list(QUARANTINE_TYPE))
    gates = {
        s.check.id: s.gate for s in select_checks(config, str(request["trigger"]), quarantined)
    }
    results = get_list(state, "results") or []
    runs: list[NewEvent] = []
    awaiting: list[str] = []
    blocked = False
    pending = False
    for item in results:
        if not isinstance(item, dict):
            continue
        item["gate"] = _collected_gate(item, gates, quarantined)
        body = item.pop("body", "")
        status = str(item["status"])
        blocking = item["gate"] == "block" and status not in (PASS, SKIP)
        if status == AWAITING_INPUT:
            awaiting.append(str(item["check_id"]))
            pending = pending or blocking
        elif blocking:
            blocked = True
        if status not in RESULT_BY_STATUS:
            continue
        levels = get_list(item, "levels") or []
        exit_code = item["exit_code"]
        duration = item["duration_s"]
        found = item.get("new_findings")
        attempts = item.get("attempts")
        digest = item.get("execution_digest")
        scope = item.get("scope_digest")
        original = item.get("reused_from")
        owner = item.get("owner")
        replay = item.get("replay_revision")
        runner = item.get("runner")
        runs.append(
            new_check_run(
                phase=phase,
                effort=effort,
                check=config.checks[str(item["check_id"])],
                trigger=str(request["trigger"]),
                levels=tuple(str(level) for level in levels),
                revision=str(request["revision"]),
                result=RESULT_BY_STATUS[status],
                exit_code=exit_code if isinstance(exit_code, int) else None,
                duration_s=float(duration) if isinstance(duration, (int, float)) else None,
                runner=runner if isinstance(runner, str) else None,
                predicted_queue_s=_optional_number(item.get("predicted_queue_s")),
                predicted_run_s=_optional_number(item.get("predicted_run_s")),
                queue_s=_optional_number(item.get("queue_s")),
                run_s=_optional_number(item.get("run_s")),
                timed_out=bool(item["timed_out"]),
                body=body if isinstance(body, str) else "",
                skip_reason=str(item["reason"]) if status == SKIP else None,
                new_findings=found if isinstance(found, int) else None,
                new_fingerprints=_texts(item, "new_fingerprints"),
                stale_baseline=_texts(item, "stale_baseline"),
                attempts=attempts if isinstance(attempts, int) else None,
                flaky=item.get("flaky") is True,
                owner=owner if owner in ("code", "outside-the-diff") else None,
                refreshed=item.get("refreshed") is True,
                failing_node_ids=_texts(item, "failing_node_ids"),
                replay_revision=replay if isinstance(replay, str) else None,
                execution_digest=digest if isinstance(digest, str) else None,
                scope_digest=scope if isinstance(scope, str) else None,
                reused_from=original if isinstance(original, str) else None,
            )
        )
    records = write_check_runs(project, runs)
    return Collected(results, records, tuple(awaiting), blocked, pending)
