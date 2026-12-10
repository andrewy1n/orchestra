"""The evidence block of a task, built from its job result."""

from __future__ import annotations

import re

from orchestra.canon.types import JsonObject
from orchestra.stage.deliver.routing import RoutedResult

_REPORT_LIMIT = 4000
_BLOCKED = re.compile(r"^[ \t`*]*BLOCKED(?:[ \t]+([\w.-]+))?:[ \t]*(.+?)[ \t`*]*$", re.MULTILINE)


def blocker_in(text: str, name: str) -> str:
    """The reason a job gave for stopping on `name`, or an empty string."""
    for found in _BLOCKED.finditer(text):
        if found.group(1) in (None, name):
            return found.group(2)
    return ""


def has_unnamed_blocker(text: str) -> bool:
    return any(found.group(1) is None for found in _BLOCKED.finditer(text))


def task_evidence(subject: str, kind: str, result: RoutedResult) -> JsonObject:
    blocker = blocker_in(result.final_text, subject)
    report = result.final_text.strip()[-_REPORT_LIMIT:] or "the job returned no report"
    evidence: JsonObject = {
        "subject": subject,
        "kind": kind,
        "result": "blocked" if blocker else "pass",
        "verdict": "inconclusive" if blocker else "pass",
        "evidence": report,
    }
    if blocker:
        evidence["blocker"] = blocker
        evidence["needs_human"] = True
    evidence["runner"] = result.runner
    evidence.update(result.pick.record())
    evidence["job_duration_s"] = round(result.duration_s, 6)
    if result.model is not None:
        evidence["model"] = result.model
    if result.tokens_total is not None:
        evidence["tokens_total"] = result.tokens_total
    if result.cost_usd is not None:
        evidence["cost_usd"] = result.cost_usd
    return evidence
