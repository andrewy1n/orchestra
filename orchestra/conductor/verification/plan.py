"""Pure verification obligation plan resolver.

Derives a typed ``VerificationPlan`` from pre-loaded configuration, Canon
records, touched composer surfaces, changed paths, and ``HEAD`` evidence with
zero filesystem, Git, or store I/O.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

from orchestra.canon.fields import record_optional_text
from orchestra.canon.payload_view import payload_field_equals
from orchestra.canon.types import Record
from orchestra.conductor.verification.evidence import head_evidence
from orchestra.conductor.verification.evidence.head_evidence import EvidenceIndex, latest
from orchestra.conductor.verification.evidence.revision import revision_matches
from orchestra.conductor.verification.path_match import glob_regex, is_protected
from orchestra.conductor.verification.standing_constraints import (
    criterion_id,
    pinned_constraints,
    touched_surfaces,
)
from orchestra.config.project_config import (
    CheckSpec,
    Dimension,
    Disposition,
    Fidelity,
    ProjectConfig,
    effective_disposition,
)
from orchestra.score.lookups import corrected_ids
from orchestra.score.planning.blueprint import Blueprint
from orchestra.score.planning.phase import Phase
from orchestra.score.planning.standing_constraint import read_standing_constraint
from orchestra.score.planning.work_item import WorkItem
from orchestra.score.workflow.workflow_blockers import is_open_finding
from orchestra.tuner.catalog.scope import paths_in_scope
from orchestra.tuner.catalog.select import SelectedCheck, select_checks

ObligationScope = Literal["task", "phase", "post-merge"]
ObligationSource = Literal[
    "blueprint",
    "domain-profile",
    "standing-constraint",
    "catalog",
    "trust-surface",
]
ObligationStatus = Literal["passed", "failed", "unbacked", "not-run", "flagged"]

_REQ_LINE_RE = re.compile(
    r"^[ \t]*(?:[-*][ \t]+)?(?:\*\*(R\d+):\*\*|\*\*(R\d+)\*\*[ \t]*:|(R\d+):)[ \t]*(.*)$"
)
_DISPOSITION_RANK: dict[Disposition, int] = {"block": 0, "surface": 1, "advise": 2}


@dataclass(frozen=True)
class Obligation:
    """One derived verification obligation in a task or phase plan."""

    id: str
    title: str
    dimension: Dimension
    fidelity: Fidelity | None
    scope: ObligationScope
    disposition: Disposition
    source: ObligationSource
    verifiers: tuple[str, ...]
    status: ObligationStatus
    evidence_ids: tuple[str, ...] = ()
    detail: str = ""


@dataclass(frozen=True)
class VerificationPlan:
    """Typed verification plan derived for a single task or phase."""

    phase: str
    domain: str | None
    kind: str
    head: str
    base: str
    changed_paths: tuple[str, ...]
    obligations: tuple[Obligation, ...]
    trust_surface_hits: tuple[str, ...] = ()

    @property
    def blocking(self) -> tuple[Obligation, ...]:
        return tuple(ob for ob in self.obligations if ob.disposition == "block")

    @property
    def surfaced(self) -> tuple[Obligation, ...]:
        return tuple(ob for ob in self.obligations if ob.disposition == "surface")

    @property
    def advisory(self) -> tuple[Obligation, ...]:
        return tuple(ob for ob in self.obligations if ob.disposition == "advise")

    @property
    def unbacked(self) -> tuple[Obligation, ...]:
        return tuple(ob for ob in self.obligations if ob.status == "unbacked")


def _surface_matches(check: CheckSpec, surface_names: set[str]) -> bool:
    if not check.surfaces:
        return True
    return any(
        glob_regex(pattern).fullmatch(name) is not None
        for pattern in check.surfaces
        for name in surface_names
    )


def _selected_disposition(
    config: ProjectConfig,
    selected: SelectedCheck,
    quarantined: frozenset[str],
) -> Disposition:
    if selected.check.id in quarantined:
        return "advise"
    dispositions: list[Disposition] = [
        effective_disposition(selected.check, config.levels.get(level_name))
        for level_name in selected.levels
    ]
    for candidate in ("block", "surface", "advise"):
        if candidate in dispositions:
            return candidate
    return effective_disposition(selected.check)


def _open_phase_finding_ids(records: Sequence[Record], phase: Phase) -> tuple[str, ...]:
    corrected = corrected_ids(records, snapshot=False)
    ids: list[str] = []
    for record in records:
        if record["id"] in corrected or not is_open_finding(record):
            continue
        if payload_field_equals(record, "phase", phase.subject):
            ids.append(record["id"])
            continue
        if record_optional_text(record, "phase") is None and payload_field_equals(
            record, "effort", phase.effort
        ):
            ids.append(record["id"])
    return tuple(ids)


def _task_check_answer(
    index: EvidenceIndex,
    check_id: str,
    subject: str,
    head: str,
) -> head_evidence.Answer:
    runs = [
        run
        for run in index.check_runs
        if revision_matches(index.check_run(run).revision, head)
        and index.check_run(run).trigger in (None, "task-close")
        and (
            index.check_run(run).check == check_id
            or check_id in {index.check_run(run).criterion_id, run["subject"]}
            or subject in {index.check_run(run).criterion_id, run["subject"]}
        )
    ]
    passing = [run for run in runs if index.check_run(run).result == "pass"]
    deciding = latest(passing)
    if deciding is not None:
        return head_evidence.Answer(True, deciding)
    latest_run = latest(runs)
    if latest_run is None:
        return head_evidence.Answer(False, None, f"no {check_id} check-run at {head}")
    result = index.check_run(latest_run).result
    return head_evidence.Answer(False, latest_run, f"latest {check_id} check-run is {result}")


def _catalog_status(
    *,
    index: EvidenceIndex,
    check: CheckSpec,
    phase: Phase,
    work_item: WorkItem | None,
    head: str,
    scope: Literal["task", "phase"],
    open_findings: tuple[str, ...],
) -> tuple[ObligationStatus, tuple[str, ...], str]:
    if not head:
        return "not-run", (), "no HEAD revision resolved"
    if check.kind == "review" and scope == "phase":
        answer = head_evidence.review_at_head(index, phase.subject, phase.effort, head)
        evidence_ids = (answer.run["id"],) if answer.run is not None else ()
        if not answer.holds:
            status: ObligationStatus = "not-run" if answer.run is None else "failed"
            return status, evidence_ids, answer.reason
        if open_findings:
            return (
                "failed",
                evidence_ids + open_findings,
                f"open human findings block review ({len(open_findings)})",
            )
        return "passed", evidence_ids, ""
    subject = (
        f"{work_item.subject}-{check.id}"
        if (scope == "task" and work_item is not None)
        else f"{phase.subject}-{check.id}"
    )
    if scope == "task":
        answer = _task_check_answer(index, check.id, subject, head)
    else:
        answer = head_evidence.check_at_head(index, check.id, subject, head)
    evidence_ids = (answer.run["id"],) if answer.run is not None else ()
    if answer.holds:
        return "passed", evidence_ids, ""
    if answer.run is None:
        return "not-run", (), answer.reason
    return "failed", evidence_ids, answer.reason


def _catalog_obligations(
    *,
    config: ProjectConfig,
    index: EvidenceIndex,
    phase: Phase,
    work_item: WorkItem | None,
    changed_paths: Sequence[str],
    runnable_paths: Sequence[str],
    surface_names: set[str],
    head: str,
    scope: Literal["task", "phase"],
    kind: str,
    quarantined: frozenset[str],
    open_findings: tuple[str, ...],
    base_replay_positive: bool,
) -> list[Obligation]:
    trigger = "task-close" if scope == "task" else "phase-verify"
    selected_checks = select_checks(config, trigger, quarantined)
    obligations: list[Obligation] = []
    for selected in selected_checks:
        check = selected.check
        scoped_paths = changed_paths if check.command is None else runnable_paths
        if check.scope and not paths_in_scope(check.scope, scoped_paths):
            continue
        if not _surface_matches(check, surface_names):
            continue
        disposition = _selected_disposition(config, selected, quarantined)
        status, evidence_ids, detail = _catalog_status(
            index=index,
            check=check,
            phase=phase,
            work_item=work_item,
            head=head,
            scope=scope,
            open_findings=open_findings,
        )
        if check.id in quarantined:
            prefix = f"quarantined check {check.id!r} downgraded to advise"
            detail = f"{prefix}; {detail}" if detail else prefix
        if (
            check.plugin == "meta-base-replay"
            and check.id not in quarantined
            and kind == "repair"
            and disposition != "advise"
            and (base_replay_positive or status == "failed")
        ):
            disposition = "block"
            if not detail:
                detail = "escalated to block because repair test passed on base"
        obligations.append(
            Obligation(
                id=f"check:{check.id}",
                title=check.id,
                dimension=check.dimension,
                fidelity=check.fidelity,
                scope=scope,
                disposition=disposition,
                source="catalog",
                verifiers=(check.id,),
                status=status,
                evidence_ids=evidence_ids,
                detail=detail,
            )
        )
    return obligations


def _requirement_descriptions(blueprint: Blueprint | None) -> dict[str, str]:
    if blueprint is None:
        return {}
    descriptions: dict[str, str] = {}
    for line in blueprint.contract.splitlines():
        match = _REQ_LINE_RE.match(line)
        if match is None:
            continue
        req_id = match.group(1) or match.group(2) or match.group(3)
        text = (match.group(4) or "").strip()
        if req_id and text and req_id not in descriptions:
            descriptions[req_id] = text
    return descriptions


def _requirement_obligations(
    *,
    config: ProjectConfig,
    index: EvidenceIndex,
    phase: Phase,
    blueprint: Blueprint | None,
    work_item: WorkItem | None,
    head: str,
    scope: Literal["task", "phase"],
    catalog_obligations: Sequence[Obligation],
) -> list[Obligation]:
    reqs = (
        blueprint.requirements
        if (scope == "phase" and blueprint is not None)
        else (work_item.requirements if (scope == "task" and work_item is not None) else ())
    )
    if not reqs:
        return []
    descriptions = _requirement_descriptions(blueprint)
    backing: list[Obligation] = []
    for ob in catalog_obligations:
        if ob.disposition != "block" or not ob.verifiers:
            continue
        spec = config.checks.get(ob.verifiers[0])
        if spec is None or spec.kind == "static" or spec.dimension == "architecture":
            continue
        if (scope == "phase" and spec.kind in ("dynamic", "review")) or (
            scope == "task" and spec.kind == "dynamic"
        ):
            backing.append(ob)
    shared_verifiers = tuple(ob.verifiers[0] for ob in backing)
    shared_evidence_ids = tuple(dict.fromkeys(ev for ob in backing for ev in ob.evidence_ids))
    if not shared_verifiers:
        shared_status: ObligationStatus = "unbacked"
        shared_detail = "no specific behavior or dynamic verifier backs this requirement"
    elif any(ob.status == "failed" for ob in backing):
        shared_status = "failed"
        failed_names = ", ".join(ob.verifiers[0] for ob in backing if ob.status == "failed")
        shared_detail = f"blocking verifier(s) failed at HEAD: {failed_names}"
    elif all(ob.status == "passed" for ob in backing):
        shared_status = "passed"
        shared_detail = ""
    else:
        shared_status = "not-run"
        missing = ", ".join(ob.verifiers[0] for ob in backing if ob.status != "passed")
        shared_detail = f"awaiting verifier(s) at HEAD: {missing}"
    obligations: list[Obligation] = []
    for req_id in reqs:
        desc = descriptions.get(req_id)
        title = f"{req_id}: {desc}" if desc else f"Requirement {req_id} ({phase.subject})"
        specific = (
            head_evidence.latest_criterion_run(
                index,
                req_id,
                phase=phase.subject,
                effort=phase.effort,
                head=head,
            )
            if head
            else None
        )
        if specific is not None:
            result = index.check_run(specific).result
            req_verifiers: tuple[str, ...] = (req_id,)
            req_evidence_ids: tuple[str, ...] = (specific["id"],)
            req_status: ObligationStatus = "passed" if result == "pass" else "failed"
            req_detail = "" if result == "pass" else f"criterion {req_id} check-run is {result}"
        else:
            req_verifiers = shared_verifiers
            req_evidence_ids = shared_evidence_ids
            req_status = shared_status
            req_detail = shared_detail
        obligations.append(
            Obligation(
                id=f"req:{req_id}",
                title=title,
                dimension="behavior",
                fidelity="judgment" if scope == "phase" else "unit",
                scope=scope,
                disposition="block",
                source="blueprint",
                verifiers=req_verifiers,
                status=req_status,
                evidence_ids=req_evidence_ids,
                detail=req_detail,
            )
        )
    return obligations


def _answer_status(answer: head_evidence.Answer) -> tuple[ObligationStatus, tuple[str, ...], str]:
    evidence_ids = (answer.run["id"],) if answer.run is not None else ()
    if answer.holds:
        return "passed", evidence_ids, ""
    if answer.run is None:
        return "not-run", (), answer.reason
    return "failed", evidence_ids, answer.reason


def _constraint_obligations(
    *,
    config: ProjectConfig,
    records: Sequence[Record],
    index: EvidenceIndex,
    phase: Phase,
    changed_paths: Sequence[str],
    head: str,
) -> list[Obligation]:
    obligations: list[Obligation] = []
    matched = pinned_constraints(records, phase.subject, changed_paths=changed_paths)
    for record in matched:
        constraint = read_standing_constraint(record)
        check_cmd = constraint.check.strip()
        if not check_cmd:
            obligations.append(
                Obligation(
                    id=f"inv:{constraint.name}",
                    title=constraint.rule,
                    dimension="invariant",
                    fidelity=None,
                    scope="phase",
                    disposition="block",
                    source="standing-constraint",
                    verifiers=(),
                    status="unbacked",
                    detail="standing constraint has no executable check command",
                )
            )
            continue
        if check_cmd in config.checks:
            spec = config.checks[check_cmd]
            verifier = spec.id
            fidelity: Fidelity | None = spec.fidelity
            answer = (
                head_evidence.check_at_head(index, spec.id, f"{phase.subject}-{spec.id}", head)
                if head
                else None
            )
        else:
            verifier = criterion_id(constraint.id)
            fidelity = "boundary"
            answer = head_evidence.criterion_runner_at_head(index, verifier, head) if head else None
        status, ev_ids, detail = (
            _answer_status(answer)
            if answer is not None
            else ("not-run", (), "no HEAD revision resolved")
        )
        obligations.append(
            Obligation(
                id=f"inv:{constraint.name}",
                title=constraint.rule,
                dimension="invariant",
                fidelity=fidelity,
                scope="phase",
                disposition="block",
                source="standing-constraint",
                verifiers=(verifier,),
                status=status,
                evidence_ids=ev_ids,
                detail=detail,
            )
        )
    return obligations


def unrunnable_constraints(
    config: ProjectConfig,
    records: Sequence[Record],
    phase: str,
    changed_paths: Sequence[str],
    runnable_paths: Sequence[str],
) -> list[str]:
    """Why a pinned standing constraint can never get passing evidence for this diff.

    `runnable_paths` leaves out deleted files, as the runner does for a scoped command.
    """
    selected = {item.check.id: item.check for item in select_checks(config, "phase-verify")}
    problems: list[str] = []
    for record in pinned_constraints(records, phase, changed_paths=changed_paths):
        constraint = read_standing_constraint(record)
        bound = constraint.check.strip()
        label = f"standing constraint {constraint.name!r}"
        if not bound:
            problems.append(f"{label} has no check")
            continue
        if bound not in config.checks:
            continue
        label = f"{label} is bound to check {bound!r}"
        check = selected.get(bound)
        if check is None:
            problem = f"{label}, which phase-verify does not select"
            if config.verification.full_suite == "ci" and bound in config.verification.suites:
                problem += (
                    ' because verification.full_suite is "ci"; bind the constraint to a check '
                    "that phase verification selects"
                )
            problems.append(problem)
        elif (
            check.command is not None
            and check.scope
            and not paths_in_scope(check.scope, runnable_paths)
        ):
            problems.append(f"{label}, whose scope matches no changed path")
    return problems


def _domain_gap_obligations(
    *,
    config: ProjectConfig,
    domain: str | None,
    existing: Sequence[Obligation],
) -> list[Obligation]:
    if domain is None:
        return [
            Obligation(
                id="domain:missing-blueprint",
                title="Phase has no active Blueprint",
                dimension="behavior",
                fidelity=None,
                scope="phase",
                disposition="surface",
                source="domain-profile",
                verifiers=(),
                status="unbacked",
                detail="phase has no active Blueprint; domain verification profile cannot be resolved",
            )
        ]
    backed_dimensions = {
        ob.dimension
        for ob in existing
        if ob.source in ("catalog", "standing-constraint") and ob.verifiers
    }
    gaps: list[Obligation] = []
    for dimension in config.expected_dimensions(domain):
        if dimension in backed_dimensions:
            continue
        gaps.append(
            Obligation(
                id=f"domain:{domain}:{dimension}",
                title=f"Uncovered {dimension} verification for {domain}",
                dimension=dimension,
                fidelity=None,
                scope="phase",
                disposition="surface",
                source="domain-profile",
                verifiers=(),
                status="unbacked",
                detail=(
                    f"domain {domain!r} expects {dimension!r} verification, "
                    "but no configured verifier covers it"
                ),
            )
        )
    return gaps


def _trust_surface_obligations(
    *,
    patterns: tuple[str, ...],
    changed_paths: Sequence[str],
    base: str,
) -> tuple[tuple[str, ...], list[Obligation]]:
    pattern_list = list(patterns)
    hits = tuple(sorted({path for path in changed_paths if is_protected(path, pattern_list)}))
    obligations = [
        Obligation(
            id=f"trust:{path}",
            title=f"Trust-surface edit: {path}",
            dimension="meta",
            fidelity="judgment",
            scope="phase",
            disposition="surface",
            source="trust-surface",
            verifiers=(),
            status="flagged",
            detail=f"matches [verification.trust_surface].paths from {base}",
        )
        for path in hits
    ]
    return hits, obligations


def resolve_verification_plan(
    config: ProjectConfig,
    records: Sequence[Record],
    phase: Phase,
    blueprint: Blueprint | None,
    changed_paths: Sequence[str],
    head: str,
    base: str,
    scope: Literal["task", "phase"] = "phase",
    *,
    kind: str = "deliver",
    work_item: WorkItem | None = None,
    base_trust_paths: tuple[str, ...] | None = None,
    quarantined: frozenset[str] = frozenset(),
    base_replay_positive: bool = False,
    runnable_paths: Sequence[str] | None = None,
) -> VerificationPlan:
    """Derive the typed VerificationPlan for a task or phase from pre-loaded state.

    A scoped command applies when it matches `runnable_paths`, which defaults to
    `changed_paths` for a caller that already left out deleted files.
    """
    clean_paths = tuple(dict.fromkeys(path for path in changed_paths if path))
    domain: str | None = blueprint.domain if blueprint is not None else None
    surfaces = touched_surfaces(records, clean_paths)
    surface_names = set(surfaces.components) | set(surfaces.interfaces)
    index = EvidenceIndex(records)
    open_findings = _open_phase_finding_ids(records, phase) if scope == "phase" else ()

    obligations: list[Obligation] = []
    catalog_obligations = _catalog_obligations(
        config=config,
        index=index,
        phase=phase,
        work_item=work_item,
        changed_paths=clean_paths,
        runnable_paths=clean_paths if runnable_paths is None else runnable_paths,
        surface_names=surface_names,
        head=head,
        scope=scope,
        kind=kind,
        quarantined=quarantined,
        open_findings=open_findings,
        base_replay_positive=base_replay_positive,
    )
    obligations.extend(catalog_obligations)
    obligations.extend(
        _requirement_obligations(
            config=config,
            index=index,
            phase=phase,
            blueprint=blueprint,
            work_item=work_item,
            head=head,
            scope=scope,
            catalog_obligations=catalog_obligations,
        )
    )
    trust_hits: tuple[str, ...] = ()
    if scope == "phase":
        constraint_records = (
            records
            if blueprint is None or any(r["id"] == blueprint.record["id"] for r in records)
            else [blueprint.record, *records]
        )
        obligations.extend(
            _constraint_obligations(
                config=config,
                records=constraint_records,
                index=index,
                phase=phase,
                changed_paths=clean_paths,
                head=head,
            )
        )
        obligations.extend(
            _domain_gap_obligations(
                config=config,
                domain=domain,
                existing=obligations,
            )
        )
        trust_patterns = (
            base_trust_paths if base_trust_paths is not None else config.trust_surface_paths
        )
        trust_hits, trust_obligations = _trust_surface_obligations(
            patterns=trust_patterns,
            changed_paths=clean_paths,
            base=base,
        )
        obligations.extend(trust_obligations)

    return VerificationPlan(
        phase=phase.subject,
        domain=domain,
        kind=kind,
        head=head,
        base=base,
        changed_paths=clean_paths,
        obligations=tuple(obligations),
        trust_surface_hits=trust_hits,
    )
