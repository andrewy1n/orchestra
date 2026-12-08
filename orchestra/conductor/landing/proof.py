"""Build the proof packet of a blueprint phase from its derived VerificationPlan."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from orchestra.canon.project import Project
from orchestra.canon.project_config import DIMENSIONS, load_project_config
from orchestra.canon.types import Record
from orchestra.conductor.landing.gate import Term
from orchestra.conductor.landing.landing import ProofPacket, read_proof_packet
from orchestra.conductor.verification.evidence.head_evidence import EvidenceIndex, latest_review
from orchestra.conductor.verification.phase_diff import Unavailable
from orchestra.conductor.verification.phase_plan import load_phase_plan, phase_quarantines
from orchestra.conductor.verification.plan import Obligation, VerificationPlan
from orchestra.conductor.verification.review.reviewer import ReviewerFinding, parse_reviewer_output
from orchestra.score.planning.phase import Phase
from orchestra.tools import Git

PROOF_PACKET = "conductor:proof-packet"
CLEAN_SURFACE = "None — trust surface untouched, all obligations backed."


def _verified_item(ob: Obligation, head: str, review_checks: frozenset[str]) -> str:
    label = ob.verifiers[0] if ob.source == "catalog" else ob.id
    run = f" ({ob.evidence_ids[0]})" if ob.evidence_ids and ob.source != "blueprint" else ""
    if label in review_checks:
        return f"`{label}` PASS at {head[:12]}{run}"
    return f"`{label}`{run}"


def _verified(
    plan: VerificationPlan, missing: Sequence[Term], review_checks: frozenset[str]
) -> str:
    lines: list[str] = []
    for dimension in DIMENSIONS:
        items = [
            _verified_item(ob, plan.head, review_checks)
            for ob in plan.blocking
            if ob.dimension == dimension and ob.status == "passed"
        ]
        if items:
            lines.append(f"- **{dimension.capitalize()}:** {', '.join(items)}")
    lines.extend(
        f"- **Not verified:** `{term.name}`" + (f" — {term.detail}" if term.detail else "")
        for term in missing
    )
    return "\n".join(lines) or "No blocking obligation applies."


def _reviewer_findings(records: Sequence[Record], phase: Phase) -> list[ReviewerFinding]:
    index = EvidenceIndex(records)
    review = latest_review(index, phase.subject, phase.effort)
    if review is None:
        return []
    return parse_reviewer_output(review.get("body") or "")["findings"]


def _note(finding: ReviewerFinding) -> str:
    return f"{finding['task']} {finding['kind']}: {finding['observed']}"


def _surface(
    plan: VerificationPlan, findings: Sequence[ReviewerFinding], deviations: Sequence[str]
) -> str:
    lines = [f"- {deviation}" for deviation in deviations]
    if plan.trust_surface_hits:
        lines.append(f"- **Trust surface modified:** {', '.join(plan.trust_surface_hits)}")
    lines.extend(f"- **Unbacked:** `{ob.id}` — {ob.detail}" for ob in plan.unbacked)
    lines.extend(
        f"- **{'Meta-verification gap' if ob.dimension == 'meta' else 'Signal'}:** "
        f"`{ob.id}` {ob.status} — {ob.detail}"
        for ob in plan.surfaced
        if ob.source != "trust-surface" and ob.status not in ("passed", "unbacked")
    )
    lines.extend(
        f"- **Reviewer judgment:** {_note(finding)}"
        for finding in findings
        if finding["severity"] == "judgment" and not finding.get("blocking")
    )
    return "\n".join(lines) or CLEAN_SURFACE


def _advisory(plan: VerificationPlan, findings: Sequence[ReviewerFinding]) -> str:
    lines = [
        f"- `{ob.id}` {ob.status}" + (f" — {ob.detail}" if ob.detail else "")
        for ob in plan.advisory
        if ob.status != "passed" or ob.detail
    ]
    lines.extend(
        f"- Reviewer {finding['severity']}: {_note(finding)}"
        for finding in findings
        if finding["severity"] != "judgment" and not finding.get("blocking")
    )
    return "\n".join(lines) or "None."


def render_proof_body(
    records: Sequence[Record],
    work: Path,
    phase: Phase,
    *,
    store: Path,
    head: str,
    base: str,
    missing: Sequence[Term],
    deviations: Sequence[str],
) -> str:
    config = load_project_config(work)
    plan = load_phase_plan(
        records,
        phase,
        repo=work,
        base=base,
        head=head,
        config=config,
        quarantined=phase_quarantines(records, work, store),
    )
    if isinstance(plan, Unavailable):
        raise ValueError(f"cannot derive the verification plan: {plan.reason}")
    git = Git(work)
    fork = git.merge_base(head, base)
    review_checks = frozenset(
        check.id for check in config.checks.values() if check.kind == "review"
    )
    findings = _reviewer_findings(records, phase)
    stat = git.text("diff", "--stat", f"{fork}..{head}") or "no tree change"
    return (
        "## Summary\n\n"
        f"- **Phase:** `{phase.subject}` (`{plan.kind}` · domain: `{plan.domain or 'none'}`)\n"
        f"- **Commit:** `{head[:12]}` (base `{base}` at `{fork[:12]}`)\n"
        f"- **Gate:** `{'BLOCKED' if missing else 'READY'}`\n\n"
        f"## Verified (Block)\n\n{_verified(plan, missing, review_checks)}\n\n"
        f"## Surface (Human Eyes)\n\n{_surface(plan, findings, deviations)}\n\n"
        f"## Advisory\n\n{_advisory(plan, findings)}\n\n"
        f"## Diff\n\n```\n{stat}\n```\n"
    )


def create_proof_packet(
    project: Project,
    work: Path,
    phase: Phase,
    *,
    head: str,
    base: str,
    deviations: Sequence[str],
) -> ProofPacket:
    body = render_proof_body(
        project.records(),
        work,
        phase,
        store=project.project_root,
        head=head,
        base=base,
        missing=(),
        deviations=deviations,
    )
    record = project.create(
        record_type=PROOF_PACKET,
        subject=phase.subject,
        payload={
            "phase": phase.subject,
            "effort": phase.effort,
            "revision": head,
            "base": Git(work).merge_base(head, base),
            "kind": "commands",
        },
        body=body,
    )
    return read_proof_packet(record)
