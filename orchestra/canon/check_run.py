"""The one reader of `tuner:check-run` records, in canon so that score and tuner can share it."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Literal

from orchestra.canon import record_payload
from orchestra.canon.errors import RecordShapeError
from orchestra.canon.fields import (
    optional_blank_text,
    optional_bool,
    optional_text_list,
    record_optional_text,
    required_text,
)
from orchestra.canon.typed_cache import cache_typed_record
from orchestra.canon.types import JsonObject, JsonValue, Record

CHECK_RUN_TYPE = "tuner:check-run"

CheckResult = Literal["pass", "fail", "blocked", "insufficient", "skip"]
CheckMethod = Literal["tdd", "check", "manual", "review"]
CheckOwner = Literal["code", "outside-the-diff"]


@dataclass(frozen=True)
class CheckRun:
    id: str
    criterion_id: str
    result: CheckResult
    revision: str
    effort: str
    phase: str | None
    method: CheckMethod
    signed_by: str
    requirement: str | None
    evidence_kind: str | None
    exit_code: int | None
    duration_s: float | None
    output_sha256: str | None
    runner: str | None
    diff_sha256: str | None
    failing_node_ids: tuple[str, ...]
    informed_by: tuple[str, ...]
    trigger: str | None
    levels: tuple[str, ...]
    check: str | None
    timed_out: bool | None
    execution_digest: str | None
    scope_digest: str | None
    signature: str | None
    reused_from: str | None
    skip_reason: str | None
    flaky: bool | None
    owner: CheckOwner | None
    recorded_at: str
    write_order: int
    record: Record
    replay_revision: str | None = None
    repair: str | None = None
    predicted_queue_s: float | None = None
    predicted_run_s: float | None = None
    queue_s: float | None = None
    run_s: float | None = None

    @property
    def check_name(self) -> str:
        return self.check or self.record["subject"]

    def signed_payload(self) -> JsonObject:
        """The stored payload, byte for byte what a signature covers."""
        return record_payload(self.record)


def _result(record: Record, payload: JsonObject) -> CheckResult:
    value = required_text(record, payload, "result")
    if (
        value == "pass"
        or value == "fail"
        or value == "blocked"
        or value == "insufficient"
        or value == "skip"
    ):
        return value
    raise RecordShapeError(
        record["id"], "result", "must be pass, fail, blocked, insufficient or skip"
    )


def _method(record: Record, payload: JsonObject) -> CheckMethod:
    value = required_text(record, payload, "method")
    if value == "tdd" or value == "check" or value == "manual" or value == "review":
        return value
    raise RecordShapeError(record["id"], "method", "must be tdd, check, manual or review")


def _optional_owner(record: Record, payload: JsonObject) -> CheckOwner | None:
    if "owner" not in payload:
        return None
    value = payload["owner"]
    if value == "code":
        return "code"
    if value == "outside-the-diff":
        return "outside-the-diff"
    raise RecordShapeError(record["id"], "owner", "must be code or outside-the-diff")


def _optional_integer(record: Record, payload: JsonObject, field: str) -> int | None:
    if field not in payload:
        return None
    value = payload[field]
    if isinstance(value, bool) or not isinstance(value, int):
        raise RecordShapeError(record["id"], field, "must be an integer")
    return value


def _optional_number(record: Record, payload: JsonObject, field: str) -> float | None:
    if field not in payload:
        return None
    value = payload[field]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RecordShapeError(record["id"], field, "must be a number")
    return value


def read_check_run(record: Record, write_order: int | None = None) -> CheckRun:
    run = _read_check_run(record)
    if write_order is None or write_order == run.write_order:
        return run
    return replace(run, write_order=write_order)


@cache_typed_record(CheckRun)
def _read_check_run(record: Record) -> CheckRun:
    payload = record_payload(record)
    repair = optional_blank_text(record, payload, "repair")
    return CheckRun(
        id=record["id"],
        criterion_id=required_text(record, payload, "criterion_id"),
        result=_result(record, payload),
        revision=required_text(record, payload, "revision"),
        effort=required_text(record, payload, "effort"),
        repair=repair,
        phase=optional_blank_text(record, payload, "phase"),
        method=_method(record, payload),
        signed_by=required_text(record, payload, "signed_by"),
        requirement=optional_blank_text(record, payload, "requirement"),
        evidence_kind=optional_blank_text(record, payload, "evidence_kind"),
        exit_code=_optional_integer(record, payload, "exit_code"),
        duration_s=_optional_number(record, payload, "duration_s"),
        output_sha256=optional_blank_text(record, payload, "output_sha256"),
        runner=optional_blank_text(record, payload, "runner"),
        diff_sha256=optional_blank_text(record, payload, "diff_sha256"),
        failing_node_ids=optional_text_list(record, payload, "failing_node_ids"),
        informed_by=optional_text_list(record, payload, "informed_by"),
        trigger=optional_blank_text(record, payload, "trigger"),
        levels=optional_text_list(record, payload, "levels"),
        check=optional_blank_text(record, payload, "check"),
        timed_out=optional_bool(record, payload, "timed_out"),
        execution_digest=optional_blank_text(record, payload, "execution_digest"),
        scope_digest=optional_blank_text(record, payload, "scope_digest"),
        signature=optional_blank_text(record, payload, "signature"),
        reused_from=optional_blank_text(record, payload, "reused_from"),
        skip_reason=optional_blank_text(record, payload, "skip_reason"),
        flaky=optional_bool(record, payload, "flaky"),
        owner=_optional_owner(record, payload),
        replay_revision=optional_blank_text(record, payload, "replay_revision"),
        predicted_queue_s=_optional_number(record, payload, "predicted_queue_s"),
        predicted_run_s=_optional_number(record, payload, "predicted_run_s"),
        queue_s=_optional_number(record, payload, "queue_s"),
        run_s=_optional_number(record, payload, "run_s"),
        recorded_at=record["recorded_at"],
        write_order=record.get("derived", {}).get("write_order", 0),
        record=record,
    )


def check_run_repair(record: Record) -> str | None:
    return record_optional_text(record, "repair")


def check_run_effort(record: Record) -> str:
    return required_text(record, record_payload(record), "effort")


def check_run_outcome(record: Record) -> tuple[CheckResult, tuple[str, ...]]:
    payload = record_payload(record)
    return _result(record, payload), optional_text_list(record, payload, "failing_node_ids")


def check_run_signature(payload: Mapping[str, object]) -> object:
    return payload.get("signature")


def check_run_record(document: Mapping[str, JsonValue] | Record) -> Record:
    """A check-run given as JSON, keeping only the envelope keys that the readers use."""
    payload = document.get("payload")
    record_id = str(document.get("id") or "<no id>")
    for key in ("id", "recorded_at"):
        if not isinstance(document.get(key), str):
            raise RecordShapeError(record_id, key, "must be a string")
    return Record(
        id=record_id,
        record_type=CHECK_RUN_TYPE,
        subject="",
        payload=payload if isinstance(payload, dict) else {},
        lifecycle_state="",
        relationships={},
        revision="",
        recorded_at=str(document.get("recorded_at")),
        body=str(document.get("body") or ""),
    )


def unrecorded_outcome(
    document: Mapping[str, JsonValue] | Record,
) -> tuple[str, JsonValue | JsonObject, str]:
    """Result, failing nodes and output of check-run JSON that carries no record type."""
    nested = document.get("payload")
    if isinstance(nested, dict):
        fields: Mapping[str, JsonValue] | Record = nested
        body = document.get("body") or nested.get("body") or nested.get("output")
    else:
        fields = document
        body = document.get("body") or document.get("output")
    return str(fields.get("result") or ""), fields.get("failing_node_ids"), str(body or "")


def check_run_names(record: Record) -> set[str]:
    """Return the subject and, when it is text, the `criterion_id` of a stored check-run."""
    criterion = record_payload(record).get("criterion_id")
    return {record["subject"], criterion} if isinstance(criterion, str) else {record["subject"]}


def read_check_runs(records: Iterable[Record], *, subject: str | None = None) -> list[CheckRun]:
    """Read the check-runs in `records`, leaving out a bad one only when a successor corrects it.

    With `subject`, read only that subject; a successor under any subject still counts.
    """
    stored = [record for record in records if record["record_type"] == CHECK_RUN_TYPE]
    corrected = {
        target
        for record in stored
        for target in (record.get("relationships") or {}).get("corrects") or []
    }
    runs: list[CheckRun] = []
    for record in stored:
        if subject is not None and record["subject"] != subject:
            continue
        try:
            runs.append(read_check_run(record))
        except RecordShapeError:
            if record["id"] not in corrected:
                raise
    return runs


def readable_records(records: Sequence[Record]) -> list[Record]:
    """`records` without corrected bad check-runs; any other bad check-run raises."""
    readable = {run.id for run in read_check_runs(records)}
    return [
        record
        for record in records
        if record["record_type"] != CHECK_RUN_TYPE or record["id"] in readable
    ]
