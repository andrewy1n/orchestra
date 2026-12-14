"""Build the proof packet of a blueprint phase from its derived VerificationPlan."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from orchestra.canon.project import Project
from orchestra.canon.project_config import DIMENSIONS, load_project_config
from orchestra.canon.types import Record
from orchestra.conductor.landing.external_comments import render_external_comments
from orchestra.conductor.landing.gate import Term, evidence_head
from orchestra.conductor.landing.landing import ProofPacket, phase_place, read_proof_packet
from orchestra.conductor.landing.packet_rules import PROOF_PACKET
from orchestra.conductor.verification.check_run_detail import (
    blocking_meta_gaps,
    obligation_detail_lines,
)
from orchestra.conductor.verification.evidence.head_evidence import EvidenceIndex, latest_review
from orchestra.conductor.verification.phase_diff import Unavailable
from orchestra.conductor.verification.phase_plan import load_phase_plan, phase_quarantines
from orchestra.conductor.verification.plan import Obligation, VerificationPlan
from orchestra.conductor.verification.review.reviewer import ReviewerFinding, parse_reviewer_output
from orchestra.score.planning.phase import Phase
from orchestra.tools import Git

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
    lines.extend(_not_verified(missing))
    return "\n".join(lines) or "No blocking obligation applies."


def _not_verified(missing: Sequence[Term]) -> list[str]:
    return [
        f"- **Not verified:** `{term.name}`" + (f" — {term.detail}" if term.detail else "")
        for term in missing
    ]


def _reviewer_findings(index: EvidenceIndex, phase: Phase) -> tuple[list[ReviewerFinding], str]:
    review = latest_review(index, phase.subject, phase.effort)
    if review is None:
        return [], ""
    parsed = parse_reviewer_output(review.get("body") or "")
    if parsed["verdict"] not in ("PASS", "NEEDS_WORK"):
        return [], f"- **Reviewer notes unavailable:** {review['id']} holds no reviewer output"
    return parsed["findings"], ""


def _retried(index: EvidenceIndex, plan: VerificationPlan) -> list[str]:
    flaky = {run["id"] for run in index.check_runs if index.check_run(run).flaky}
    return [
        f"- `{ob.id}` passed only on a retry"
        for ob in plan.obligations
        if ob.source == "catalog" and flaky.intersection(ob.evidence_ids)
    ]


def _note(finding: ReviewerFinding) -> str:
    return f"{finding['task']} {finding['kind']}: {finding['observed']}"


def _surface(
    plan: VerificationPlan,
    findings: Sequence[ReviewerFinding],
    notices: Sequence[str],
    index: EvidenceIndex,
) -> str:
    lines = list(notices)
    if plan.trust_surface_hits:
        lines.append(f"- **Trust surface modified:** {', '.join(plan.trust_surface_hits)}")
    lines.extend(f"- **Unbacked:** `{ob.id}` — {ob.detail}" for ob in plan.unbacked)
    surfaced = [
        ob
        for ob in plan.surfaced
        if ob.source != "trust-surface" and ob.status not in ("passed", "unbacked")
    ]
    for ob in [*blocking_meta_gaps(plan), *surfaced]:
        label = "Meta-verification gap" if ob.dimension == "meta" else "Signal"
        lines.append(f"- **{label}:** `{ob.id}` {ob.status} — {ob.detail}")
        lines.extend(f"  {line}" for line in obligation_detail_lines(index, ob))
    lines.extend(
        f"- **Reviewer judgment:** {_note(finding)}"
        for finding in findings
        if finding["severity"] == "judgment" and not finding.get("blocking")
    )
    return "\n".join(lines) or CLEAN_SURFACE


def _advisory(
    plan: VerificationPlan,
    findings: Sequence[ReviewerFinding],
    retried: Sequence[str],
    index: EvidenceIndex,
) -> str:
    lines = [
        f"- `{ob.id}` {ob.status}" + (f" — {ob.detail}" if ob.detail else "")
        for ob in plan.advisory
        if ob.status != "passed" or ob.detail
    ]
    detail_lines: list[str] = []
    for ob in plan.advisory:
        if ob.status in ("passed", "unbacked"):
            continue
        detail_lines.extend(f"  {line}" for line in obligation_detail_lines(index, ob))
    lines.extend(detail_lines)
    lines.extend(retried)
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
    draft: bool = False,
) -> str:
    """Judge evidence against the Landing base like the gate; `base` is the pull request base."""
    config = load_project_config(work)
    index = EvidenceIndex(records)
    place = phase_place(phase, store)
    evidence, _ = evidence_head(index, phase, work, place.base)
    plan = load_phase_plan(
        records,
        phase,
        repo=work,
        base=place.base,
        head=evidence,
        config=config,
        quarantined=phase_quarantines(records, place.repo, store),
    )
    git = Git(work)
    fork = git.merge_base(head, base)
    notices = [f"- {deviation}" for deviation in deviations]
    if isinstance(plan, Unavailable):
        if not draft:
            raise ValueError(f"cannot derive the verification plan: {plan.reason}")
        title = f"`{phase.subject}`"
        verified = "\n".join(_not_verified(missing)) or "Nothing is verified."
        surface = "\n".join([*notices, f"- **Verification plan unavailable:** {plan.reason}"])
        advisory = "None."
    else:
        title = f"`{phase.subject}` (`{plan.kind}` · domain: `{plan.domain or 'none'}`)"
        review_checks = frozenset(
            check.id for check in config.checks.values() if check.kind == "review"
        )
        findings, unreadable = _reviewer_findings(index, phase)
        if unreadable:
            notices.append(unreadable)
        verified = _verified(plan, missing, review_checks)
        surface = _surface(plan, findings, notices, index)
        advisory = _advisory(plan, findings, _retried(index, plan), index)
    reviewed = (
        ""
        if head.startswith(evidence)
        else f"- **Evidence:** read at the reviewed commit `{evidence[:12]}`\n"
    )
    stat = git.text("diff", "--stat", f"{fork}..{head}") or "no tree change"
    external = render_external_comments(records, phase.subject)
    comments = f"{external}\n\n" if external else ""
    return (
        "## Summary\n\n"
        f"- **Phase:** {title}\n"
        f"- **Commit:** `{head[:12]}` (base `{base}` at `{fork[:12]}`)\n"
        f"{reviewed}"
        f"- **Gate:** {'`BLOCKED` (draft)' if draft or missing else '`READY`'}\n\n"
        f"## Verified (Block)\n\n{verified}\n\n"
        f"## Surface (Human Eyes)\n\n{surface}\n\n"
        f"## Advisory\n\n{advisory}\n\n"
        f"{comments}"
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
