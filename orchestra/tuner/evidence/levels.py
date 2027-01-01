from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from orchestra.canon.types import JsonObject

FailureOwner = Literal["code", "outside-the-diff"]
CheckKind = Literal["static", "dynamic", "review", "human"]
CheckResult = Literal["pass", "fail", "blocked", "insufficient", "skip"]

SIGNED_BY = "orchestra levels"
TIMEOUT_EXIT_CODE = 124

_KIND_MAP: dict[CheckKind, tuple[str, str]] = {
    "static": ("static", "check"),
    "dynamic": ("runtime", "check"),
    "review": ("review", "review"),
    "human": ("other", "manual"),
}


def build_check_run_payload(
    *,
    subject: str,
    check: str,
    kind: CheckKind,
    trigger: str,
    levels: tuple[str, ...],
    revision: str,
    result: CheckResult,
    effort: str,
    phase: str | None = None,
    exit_code: int | None = None,
    duration_s: float | None = None,
    runner: str | None = None,
    predicted_queue_s: float | None = None,
    predicted_run_s: float | None = None,
    queue_s: float | None = None,
    run_s: float | None = None,
    timed_out: bool = False,
    execution_digest: str | None = None,
    scope_digest: str | None = None,
    signature: str | None = None,
    reused_from: str | None = None,
    skip_reason: str | None = None,
    new_findings: int | None = None,
    new_fingerprints: Sequence[str] = (),
    stale_baseline: Sequence[str] = (),
    attempts: int | None = None,
    flaky: bool = False,
    owner: FailureOwner | None = None,
    refreshed: bool = False,
    failing_node_ids: Sequence[str] = (),
    replay_revision: str | None = None,
) -> JsonObject:
    if result == "skip" and not (skip_reason and skip_reason.strip()):
        raise ValueError("a skip result requires a non-empty skip_reason")
    if reused_from is not None and not reused_from.strip():
        raise ValueError("reused_from must name the original record")
    evidence_kind, method = _KIND_MAP[kind]
    payload: JsonObject = {
        "criterion_id": f"{subject}-{check}",
        "check": check,
        "trigger": trigger,
        "levels": list(levels),
        "revision": revision,
        "result": "fail" if timed_out else result,
        "effort": effort,
        "method": method,
        "evidence_kind": evidence_kind,
        "signed_by": SIGNED_BY,
    }
    if timed_out:
        payload["timed_out"] = True
        payload["exit_code"] = TIMEOUT_EXIT_CODE
    elif exit_code is not None:
        payload["exit_code"] = exit_code
    if duration_s is not None:
        payload["duration_s"] = duration_s
    if new_findings is not None:
        payload["new_findings"] = new_findings
        payload["new_fingerprints"] = list(new_fingerprints)
        payload["stale_baseline"] = list(stale_baseline)
    if attempts is not None:
        payload["attempt_count"] = attempts
        payload["flaky"] = flaky
    if refreshed:
        payload["refreshed"] = True
    if failing_node_ids:
        payload["failing_node_ids"] = list(failing_node_ids)
    optional = {
        "replay_revision": replay_revision,
        "owner": owner,
        "execution_digest": execution_digest,
        "scope_digest": scope_digest,
        "signature": signature,
        "reused_from": reused_from,
        "skip_reason": skip_reason,
        "runner": runner,
        "predicted_queue_s": predicted_queue_s,
        "predicted_run_s": predicted_run_s,
        "queue_s": queue_s,
        "run_s": run_s,
    }
    for name, value in optional.items():
        if value is not None:
            payload[name] = value
    if phase:
        payload["phase"] = phase
    return payload
