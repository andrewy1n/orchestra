"""Short detail lines from the stored body of a meta plugin check-run."""

from __future__ import annotations

import json

from orchestra.canon.types import JsonValue
from orchestra.conductor.verification.evidence.head_evidence import EvidenceIndex
from orchestra.conductor.verification.plan import Obligation, VerificationPlan

DETAIL_LINE_LIMIT = 10


def plugin_body_lines(body: str, limit: int = DETAIL_LINE_LIMIT) -> tuple[str, ...]:
    """Summary, counts and top items of a plugin JSON body; empty when the body is not one."""
    try:
        document: JsonValue = json.loads(body)
    # nosemgrep: orchestra.fail-loud-except -- a body that is not a plugin JSON report has no detail lines
    except ValueError:
        return ()
    if not isinstance(document, dict):
        return ()
    lines: list[str] = []
    summary = document.get("summary")
    if isinstance(summary, str) and summary:
        lines.append(summary)
    for key, value in document.items():
        if isinstance(value, list) and value:
            lines.append(f"{key} ({len(value)}):")
            lines.extend(f"- {_item(entry)}" for entry in value)
    if len(lines) > limit:
        hidden = len(lines) - (limit - 1)
        lines = [*lines[: limit - 1], f"... {hidden} more lines in the check-run body"]
    return tuple(lines)


def obligation_detail_lines(
    index: EvidenceIndex, obligation: Obligation, limit: int = DETAIL_LINE_LIMIT
) -> tuple[str, ...]:
    if obligation.source != "catalog" or not obligation.verifiers:
        return ()
    if obligation.dimension != "meta" or not obligation.evidence_ids:
        return ()
    run_id = obligation.evidence_ids[0]
    for run in index.check_runs:
        if run["id"] == run_id:
            return plugin_body_lines(str(run.get("body") or ""), limit)
    return ()


def blocking_meta_gaps(plan: VerificationPlan) -> tuple[Obligation, ...]:
    """Blocking meta check obligations that did not pass; the plan lists no other place for them."""
    return tuple(
        ob
        for ob in plan.blocking
        if ob.source == "catalog"
        and ob.dimension == "meta"
        and ob.status not in ("passed", "unbacked")
    )


def _item(value: JsonValue) -> str:
    return value if isinstance(value, str) else json.dumps(value, sort_keys=True)
