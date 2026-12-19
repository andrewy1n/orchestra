"""List external pull request comments in the proof packet and the pull request body."""

from __future__ import annotations

import re
from collections.abc import Sequence

from orchestra.canon.sections import body_section
from orchestra.canon.types import Record
from orchestra.conductor.verification.repair_pass import RepairPass, phase_repair_passes
from orchestra.score.lookups import corrected_ids
from orchestra.tuner.evidence.evidence_facts import FINDING_TYPE
from orchestra.tuner.evidence.records import Finding, read_finding

EXTERNAL_START = "<!-- orchestra:external -->"
EXTERNAL_END = "<!-- orchestra:external-end -->"
_BLOCK = re.compile(f"{re.escape(EXTERNAL_START)}.*?{re.escape(EXTERNAL_END)}", re.DOTALL)
_REPLY_LEAD = "<!-- orchestra:reply"
_CLASS_BY_STATE = {
    "asserted": "fix",
    "supported": "fix",
    "refuted": "decline",
    "disputed": "escalate",
    "retracted": "retracted",
}


def _comment_order(subject: str) -> tuple[int, str]:
    parts = subject.split(":", 2)
    raw = parts[1] if len(parts) > 1 else ""
    number = int(raw) if raw.isascii() and raw.isdigit() else 2**63
    return (number, subject)


def _reason(note: str | None) -> str:
    if not note:
        return ""
    text = note.strip()
    first, separator, rest = text.partition("\n")
    if first.startswith(_REPLY_LEAD) and first.rstrip().endswith("-->"):
        text = rest.strip() if separator else ""
    for lead in ("Not changed:", "Needs your decision:"):
        if text.startswith(lead):
            text = text.removeprefix(lead).strip()
            break
    return " ".join(text.split())


def repair_commit_for(passes: Sequence[RepairPass], fingerprint: str) -> str:
    names = {fingerprint, f"finding:{fingerprint}"}
    for repair in reversed(passes):
        if names.isdisjoint(repair.addressed):
            continue
        if repair.commits:
            return repair.commits[-1]
        return repair.result_revision
    return ""


def _class_name(finding: Finding) -> str:
    state = finding.record["lifecycle_state"]
    try:
        return _CLASS_BY_STATE[state]
    except KeyError:
        raise ValueError(
            f"comment {finding.record['subject']} is in state {state}, which has no class"
        ) from None


def _comments(records: Sequence[Record], phase: str) -> list[Finding]:
    corrected = corrected_ids(records, snapshot=False)
    found: list[Finding] = []
    for record in records:
        if record["id"] in corrected or record["record_type"] != FINDING_TYPE:
            continue
        if not record["subject"].startswith("comment:"):
            continue
        finding = read_finding(record)
        if finding.phase == phase:
            found.append(finding)
    found.sort(key=lambda finding: _comment_order(finding.record["subject"]))
    return found


def safe_comment_text(text: str) -> str:
    return text.replace("@", "@\u200b").replace("<!--", "&lt;!--")


def external_comment_marker(finding: Finding) -> str:
    return f"<!-- orchestra:external finding={finding.record['subject']} -->"


def external_comment_reason(finding: Finding) -> str:
    if finding.record["lifecycle_state"] == "retracted":
        return "A later comment answered the escalation."
    reason = body_section(finding.record.get("body") or "", "Consequence")
    if reason.startswith("Reason: "):
        return reason.removeprefix("Reason: ")
    return _reason(finding.resolution_note)


def _entry(finding: Finding, passes: Sequence[RepairPass]) -> str:
    commit = (
        repair_commit_for(passes, finding.record["subject"])
        if finding.record["lifecycle_state"] == "supported"
        else ""
    )
    handling = f"`{commit}`" if commit else safe_comment_text(external_comment_reason(finding))
    shown = f" — {handling}" if handling else ""
    return f"- {finding.basis} — {_class_name(finding)}{shown} {external_comment_marker(finding)}"


def render_external_comments(records: Sequence[Record], phase: str) -> str:
    """List each external comment of a phase with its class and its commit or reason."""
    comments = _comments(records, phase)
    if not comments:
        return ""
    passes = phase_repair_passes(records, phase)
    lines = [_entry(finding, passes) for finding in comments]
    body = "\n".join(lines)
    return f"## External comments\n\n{EXTERNAL_START}\n{body}\n{EXTERNAL_END}"


def replace_external_comments(body: str, section: str) -> str:
    """Replace the external comments block in a pull request body, or append it."""
    cleaned = section.strip()
    if not cleaned:
        return body
    found = _BLOCK.search(cleaned)
    block = found.group(0) if found is not None else cleaned
    if _BLOCK.search(body):
        return _BLOCK.sub(lambda match: block, body, count=1)
    if not body.strip():
        return f"{cleaned}\n"
    return f"{body.rstrip()}\n\n{cleaned}\n"
