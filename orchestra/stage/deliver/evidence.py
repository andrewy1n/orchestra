"""The evidence block of a task, built from its job result."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, get_args

from orchestra.canon.fields import record_optional_text
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.agents.telemetry import EventOwner
from orchestra.score.lookups import corrected_ids
from orchestra.score.workflow.workflow_blockers import is_open_finding

if TYPE_CHECKING:
    from orchestra.stage.deliver.routing import RoutedResult

BlockerKind = Literal["contract-gate", "contract-repo", "environment"]
BLOCKER_KINDS: tuple[BlockerKind, ...] = get_args(BlockerKind)

POST_MERGE_BASIS = "post-merge GitHub Actions run "


def post_merge_blockers(records: list[Record]) -> list[str]:
    corrected = corrected_ids(records)
    bases = {
        f"tuner:check-run {record['id']}"
        for record in records
        if record["record_type"] == "tuner:check-run"
        and record_optional_text(record, "trigger") == "post-merge"
    }
    found: list[str] = []
    for record in records:
        if record["id"] in corrected or not is_open_finding(record):
            continue
        basis = record_optional_text(record, "basis") or ""
        if basis in bases or basis.startswith(POST_MERGE_BASIS):
            found.append(record["subject"])
    return found


StopReason = Literal[
    "base-failure",
    "environment",
    "contract-repo",
    "contract-gate",
    "unspecified",
    "repair-stalled",
    "repair-no-input",
    "review-blocking",
    "task-refused",
    "needs-human",
    "merge-refused",
    "unmerged",
    "gate",
    "land-checks",
    "contract-contradiction",
]
STOP_REASON_PRIORITY: tuple[StopReason, ...] = get_args(StopReason)


def stop_owner(reason: StopReason) -> EventOwner:
    return "environment" if reason in ("environment", "base-failure") else "contract"


_REPORT_LIMIT = 4000
_BLOCKED = re.compile(r"^[ \t`*]*BLOCKED(?:[ \t]+([\w.-]+))?:[ \t]*(.+?)[ \t`*]*$", re.MULTILINE)


@dataclass(frozen=True)
class Blocker:
    kind: BlockerKind | Literal["unspecified"]
    reason: str

    def __str__(self) -> str:
        return f"{self.kind}: {self.reason}"


def blocker_in(text: str, name: str) -> Blocker | None:
    """The blocker a job reported for `name`."""
    for found in _BLOCKED.finditer(text):
        if found.group(1) in (None, name):
            return parse_blocker(found.group(2))
    return None


def parse_blocker(body: str, *, stored: bool = False) -> Blocker:
    prefix, separator, reason = body.partition(":")
    if separator and reason.strip():
        for kind in BLOCKER_KINDS:
            if prefix == kind:
                return Blocker(kind, reason.strip())
        if stored and prefix == "unspecified":
            return Blocker("unspecified", reason.strip())
    return Blocker("unspecified", body)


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
        evidence["blocker"] = str(blocker)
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
