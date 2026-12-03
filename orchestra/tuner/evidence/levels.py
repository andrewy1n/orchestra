from __future__ import annotations

from typing import Literal

from orchestra.canon.types import JsonObject

CheckKind = Literal["static", "dynamic", "review", "human"]
CheckResult = Literal["pass", "fail", "blocked", "insufficient"]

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
    exit_code: int | None = None,
    duration_s: float | None = None,
    timed_out: bool = False,
) -> JsonObject:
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
    return payload
