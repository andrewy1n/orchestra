from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from orchestra.canon import record_payload
from orchestra.canon.check_run import read_check_runs
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.tasks.assignment import failed_attempt
from orchestra.score.facts.detail_facts import DECISION_TYPE
from orchestra.score.facts.work_item_facts import decision_choice
from orchestra.tools.errors import OrchestraError
from orchestra.tuner.evidence.evidence_facts import FINDING_TYPE, OBSERVATION_TYPE
from orchestra.tuner.evidence.record_facts import finding_facts, observation_text

ASSIGNMENT_AMENDMENT_TYPE = "conductor:assignment-amendment"
EXECUTION_REPORT_TYPE = "conductor:execution-report"
FAILED_ATTEMPT_TYPE = "conductor:failed-attempt"

RELATED_KINDS: dict[str, str] = {
    FINDING_TYPE: "finding",
    DECISION_TYPE: "decision",
    FAILED_ATTEMPT_TYPE: "failed-attempt",
    OBSERVATION_TYPE: "observation",
}

_CHECK_OUTCOME = {"pass": "passed", "fail": "failed"}


@dataclass(frozen=True)
class ReportFacts:
    result: str
    verdict: str
    revision: str
    runner: str = ""
    model: str = ""
    tokens_total: int | None = None
    cost_usd: float | None = None
    job_duration_s: float | None = None
    pool: tuple[str, ...] = ()
    policy: str = ""
    dropped: tuple[str, ...] = ()
    tier_moves: tuple[str, ...] = ()


@dataclass(frozen=True)
class TimelineEntry:
    kind: str
    record: Record
    summary: str
    revision: str


class ReportFactsError(OrchestraError, ValueError):
    """A report payload field is present and has the wrong type."""


def _text(fields: JsonObject, key: str) -> str:
    if key not in fields or fields[key] is None:
        return ""
    value = fields[key]
    if isinstance(value, str):
        return value
    raise ReportFactsError(f"{key} must be a string")


def assignment_executor(record: Record) -> str:
    return _text(record_payload(record), "executor")


def _int(fields: JsonObject, key: str) -> int | None:
    if key not in fields or fields[key] is None:
        return None
    value = fields[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ReportFactsError(f"{key} must be an integer")
    return value


def _number(fields: JsonObject, key: str) -> float | None:
    if key not in fields or fields[key] is None:
        return None
    value = fields[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ReportFactsError(f"{key} must be a number")
    return float(value)


def _texts(fields: JsonObject, key: str) -> tuple[str, ...]:
    if key not in fields or fields[key] is None:
        return ()
    value = fields[key]
    if not isinstance(value, list):
        raise ReportFactsError(f"{key} must be a list of strings")
    names = tuple(item for item in value if isinstance(item, str))
    if len(names) != len(value):
        raise ReportFactsError(f"{key} must be a list of strings")
    return names


def report_facts(record: Record) -> ReportFacts:
    payload = record_payload(record)
    return ReportFacts(
        result=_text(payload, "result"),
        verdict=_text(payload, "verdict"),
        revision=_text(payload, "revision"),
        runner=_text(payload, "runner"),
        model=_text(payload, "model"),
        tokens_total=_int(payload, "tokens_total"),
        cost_usd=_number(payload, "cost_usd"),
        job_duration_s=_number(payload, "job_duration_s"),
        pool=_texts(payload, "pool"),
        policy=_text(payload, "policy"),
        dropped=_texts(payload, "dropped"),
        tier_moves=_texts(payload, "tier_moves"),
    )


def related_text(record: Record) -> str:
    record_type = record["record_type"]
    if record_type == FINDING_TYPE:
        return finding_facts(record).claim
    if record_type == DECISION_TYPE:
        choice = decision_choice(record)
        return choice if isinstance(choice, str) else ""
    if record_type == FAILED_ATTEMPT_TYPE:
        return failed_attempt(record).attempted_action
    if record_type == OBSERVATION_TYPE:
        return observation_text(record)
    return ""


def timeline_entries(
    assignments: Sequence[Record],
    amendments: Sequence[Record],
    reports: Sequence[Record],
    checks: Sequence[Record],
) -> list[TimelineEntry]:
    entries = [
        TimelineEntry("assignment", record, f"assigned to {assignment_executor(record)}", "")
        for record in assignments
    ]
    entries.extend(TimelineEntry("assignment-amendment", r, "amended", "") for r in amendments)
    for record in reports:
        facts = report_facts(record)
        entries.append(
            TimelineEntry("execution-report", record, f"reported {facts.verdict}", facts.revision)
        )
    for check in read_check_runs(checks):
        outcome = _CHECK_OUTCOME.get(check.result, check.result)
        entries.append(
            TimelineEntry(
                "check-run", check.record, f"{check.method} check {outcome}".strip(), check.revision
            )
        )
    return entries
