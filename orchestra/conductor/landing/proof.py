"""Build the proof packet of a blueprint phase from its recorded evidence."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from orchestra.canon.check_run import CheckRun, read_check_runs
from orchestra.canon.project import Project
from orchestra.canon.project_config import load_project_config
from orchestra.canon.types import Record
from orchestra.conductor.landing.landing import ProofPacket, read_proof_packet
from orchestra.conductor.verification.evidence.head_evidence import EvidenceIndex, latest_review
from orchestra.conductor.verification.review.trust_surface import changed_trust_surface_paths
from orchestra.score.lookups import direct_corrected_ids, record_order
from orchestra.score.planning.blueprint import Blueprint, contract_requirements
from orchestra.score.planning.phase import Phase
from orchestra.tools import Git
from orchestra.tuner.catalog import select_checks

PROOF_PACKET = "conductor:proof-packet"
VERIFY_TRIGGER = "phase-verify"


def _latest_checks(records: Sequence[Record], phase: str) -> list[CheckRun]:
    corrected = direct_corrected_ids(records)
    latest: dict[str, CheckRun] = {}
    for run in sorted(read_check_runs(records), key=lambda run: record_order(run.record)):
        if run.id in corrected or run.record["subject"] != phase:
            continue
        if run.trigger == VERIFY_TRIGGER and run.check:
            latest[run.check] = run
    return [latest[check] for check in sorted(latest)]


def render_proof_body(
    records: Sequence[Record],
    work: Path,
    phase: Phase,
    blueprint: Blueprint,
    *,
    head: str,
    base: str,
    deviations: Sequence[str],
) -> str:
    git = Git(work)
    fork = git.merge_base(head, base)
    requirements = "\n".join(
        f"- {requirement}: {text}"
        for requirement, text in contract_requirements(blueprint.contract)
    )
    runs = _latest_checks(records, phase.subject)
    index = EvidenceIndex(records)
    review = latest_review(index, phase.subject, phase.effort)
    if review is not None and review["id"] not in {run.id for run in runs}:
        runs.append(index.check_run(review))
    selected = select_checks(load_project_config(work), VERIFY_TRIGGER)
    ran = {run.check for run in runs}
    checks = (
        "\n".join(
            [
                *(
                    f"- {run.check or run.criterion_id}: {run.result} at {run.revision[:12]} ({run.id})"
                    for run in runs
                ),
                *(
                    f"- {item.check.id}: not run"
                    for item in selected
                    if item.check.id not in ran and (item.check.kind != "review" or review is None)
                ),
            ]
        )
        or "No check-run is recorded."
    )
    trust_hits = changed_trust_surface_paths(work, base=fork, phase_head=head)
    attention_items = [
        *(f"- {deviation}" for deviation in deviations),
        *(f"- Trust surface modified: {path}" for path in trust_hits),
    ]
    attention = "\n".join(attention_items) or "None."
    stat = git.text("diff", "--stat", f"{fork}..{head}") or "no tree change"
    return (
        f"## Look\n\nCompare the diff with the contract.\n\n{requirements}\n\n"
        f"## Machine\n\n{checks}\n\n"
        f"## Attention\n\n{attention}\n\n"
        f"## Diff\n\n```\n{stat}\n```\n"
    )


def create_proof_packet(
    project: Project,
    work: Path,
    phase: Phase,
    blueprint: Blueprint,
    *,
    head: str,
    base: str,
    deviations: Sequence[str],
) -> ProofPacket:
    body = render_proof_body(
        project.records(),
        work,
        phase,
        blueprint,
        head=head,
        base=base,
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
