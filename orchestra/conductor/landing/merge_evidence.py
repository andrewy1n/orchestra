from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from orchestra.canon.extensions import resolve_plugin, validate_plugin_config
from orchestra.canon.fields import record_optional_text
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.conductor.landing import gate
from orchestra.conductor.landing.landing import (
    latest_landing,
    latest_pull_request,
    phase_place,
    proof_packet,
)
from orchestra.config.project_config import ProjectConfig, load_project_config
from orchestra.score.lookups import corrected_ids
from orchestra.score.planning.phase import Phase, current_phase_model
from orchestra.score.workflow.workflow_blockers import is_open_finding
from orchestra.tools import Git
from orchestra.tools.errors import OrchestraError

CheckState = Literal["pass", "fail", "pending", "missing"]


@dataclass(frozen=True)
class EvidenceRequest:
    root: Path
    pull_request_url: str
    config: JsonObject
    include_closed: bool = False


@dataclass(frozen=True)
class RequiredCheck:
    name: str
    source: str = ""


@dataclass(frozen=True)
class CheckEvidence:
    check: RequiredCheck
    state: CheckState
    revision: str
    run_url: str = ""
    started_at: datetime | None = None
    completed_at: datetime | None = None


@dataclass(frozen=True)
class EvidenceSnapshot:
    head: str
    required_checks: tuple[RequiredCheck, ...] = ()
    results: tuple[CheckEvidence, ...] = ()
    unresolved: str = ""


class EvidenceError(OrchestraError, ValueError):
    pass


@runtime_checkable
class EvidenceAdapter(Protocol):
    def read(self, request: EvidenceRequest) -> EvidenceSnapshot: ...


def collect_evidence(
    root: Path,
    pull_request_url: str,
    config: ProjectConfig,
    *,
    include_closed: bool = False,
) -> EvidenceSnapshot:
    name = config.merge_evidence_adapter
    if name is None:
        raise EvidenceError("merge_evidence.adapter must be configured")
    registration = resolve_plugin("conductor.merge_evidence", name, key="merge_evidence.adapter")
    parameters = config.merge_evidence_config
    validate_plugin_config(
        name, registration.descriptor.config_shape, parameters, key="merge_evidence.config"
    )
    try:
        factory = registration.load()
    except (ImportError, AttributeError) as error:
        raise EvidenceError(f"cannot load CI evidence adapter {name!r}: {error}") from error
    if not callable(factory):
        raise EvidenceError(f"CI evidence adapter {name!r} is not constructible")
    try:
        adapter = factory()
    except TypeError as error:
        raise EvidenceError(f"cannot construct CI evidence adapter {name!r}: {error}") from error
    if not isinstance(adapter, EvidenceAdapter):
        raise EvidenceError(f"CI evidence adapter {name!r} has no read method")
    snapshot = _read(
        adapter, EvidenceRequest(root, pull_request_url, dict(parameters), include_closed)
    )
    if not isinstance(snapshot, EvidenceSnapshot):
        raise EvidenceError("CI evidence adapter must return EvidenceSnapshot")
    if (problem := evidence_problem(snapshot)) is not None:
        raise EvidenceError(problem)
    return snapshot


def _read(adapter: EvidenceAdapter, request: EvidenceRequest) -> object:
    return adapter.read(request)


def evidence_problem(snapshot: EvidenceSnapshot) -> str | None:
    if not snapshot.head and not snapshot.unresolved:
        return "CI evidence has no pull request head"
    required = set(snapshot.required_checks)
    if len(required) != len(snapshot.required_checks) or any(not item.name for item in required):
        return "CI evidence has an invalid required check set"
    seen: set[RequiredCheck] = set()
    for result in snapshot.results:
        if result.check not in required or result.check in seen:
            return "CI evidence has an unexpected or duplicate check result"
        if result.state not in ("pass", "fail", "pending", "missing"):
            return "CI evidence has an invalid check state"
        if result.state != "missing" and not result.revision:
            return "CI check evidence has no checked revision"
        seen.add(result.check)
    return None


def _phase_evidence(
    project: Project, records: list[Record], phase: Phase, work: Path, head: str
) -> tuple[str, list[str], str | None]:
    if not head:
        return "unresolved", ["pull request head is unavailable"], None
    packet = proof_packet(records, phase, head)
    if packet is None:
        return "blocked", [f"no phase proof packet for {head}"], None
    if Git(work).head() != head:
        return "blocked", ["phase worktree HEAD differs from the pull request head"], packet.id
    terms = gate.gate_terms(project, phase.subject, head_worktree=work)
    missing = phase_blockers(terms)
    if Git(work).head() != head:
        return "unresolved", ["phase worktree head changed during refresh"], packet.id
    return ("blocked" if missing else "pass"), missing, packet.id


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


def phase_blockers(terms: Sequence[gate.Term]) -> list[str]:
    return gate.format_missing(gate.missing_terms(terms))


CIIssueKind = Literal["ci-unreadable", "ci-missing", "ci-stale", "ci-pending", "ci-failed"]


@dataclass(frozen=True)
class CIIssue:
    kind: CIIssueKind
    detail: str


def ci_issues(snapshot: EvidenceSnapshot) -> list[CIIssue]:
    issues: list[CIIssue] = []
    if snapshot.unresolved:
        issues.append(CIIssue("ci-unreadable", snapshot.unresolved))
    elif not snapshot.required_checks:
        issues.append(CIIssue("ci-unreadable", "no required CI checks are configured"))
    results = {evidence.check: evidence for evidence in snapshot.results}
    for check in snapshot.required_checks:
        label = f"{check.name} ({check.source})" if check.source else check.name
        result = results.get(check)
        if result is None or result.state == "missing":
            issues.append(CIIssue("ci-missing", f"{label}: required CI result is missing"))
        elif result.revision != snapshot.head:
            issues.append(CIIssue("ci-stale", f"{label}: CI result covers {result.revision}"))
        elif result.state == "pending":
            issues.append(CIIssue("ci-pending", f"{label}: required CI check is pending"))
        elif result.state == "fail":
            issues.append(CIIssue("ci-failed", f"{label}: required CI check failed"))
    return issues


def refresh_recommendation(project: Project, phase_slug: str) -> JsonObject:
    records = project.records()
    phase = current_phase_model(phase_slug, records)
    if phase is None:
        raise EvidenceError(f"unknown phase {phase_slug!r}")
    work = phase_place(phase, project.project_root).worktree
    landing = latest_landing(records, phase_slug)
    if landing is not None and not landing.number:
        landing = latest_pull_request(records, phase_slug)
    if landing is None or not landing.url:
        raise EvidenceError(f"no pull request recorded for {phase_slug!r}")

    if not work.is_dir():
        raise EvidenceError(f"phase worktree {work} is missing")
    config = load_project_config(work)
    provider = config.merge_evidence_adapter
    if provider is None:
        raise EvidenceError("merge_evidence.adapter must be configured")
    snapshot = collect_evidence(work, landing.url, config)

    phase_status, phase_issues, packet = _phase_evidence(
        project, records, phase, work, snapshot.head
    )
    ci = ci_issues(snapshot)
    ci_failed = any(issue.kind == "ci-failed" for issue in ci)
    ci_unresolved = any(issue.kind != "ci-failed" for issue in ci)
    if ci_unresolved or phase_status == "unresolved":
        recommendation = "unresolved"
    elif phase_status == "blocked" or ci_failed:
        recommendation = "blocked"
    else:
        recommendation = "ready"

    checks: list[JsonValue] = [
        {
            "name": result.check.name,
            "source": result.check.source,
            "state": result.state,
            "revision": result.revision,
            "run_url": result.run_url,
        }
        for result in snapshot.results
    ]
    required: list[JsonValue] = [
        {"name": check.name, "source": check.source} for check in snapshot.required_checks
    ]
    output: JsonObject = {
        "phase": phase_slug,
        "provider": provider,
        "pull_request": landing.url,
        "head": snapshot.head,
        "phase_verification": phase_status,
        "proof_packet": packet,
        "required_checks": required,
        "checks": checks,
        "recommendation": recommendation,
        "blockers": [*phase_issues, *(issue.detail for issue in ci)],
    }
    observation = project.create(
        record_type="conductor:ci-observation",
        subject=phase_slug,
        payload={
            "phase": phase_slug,
            "effort": phase.effort,
            "provider": provider,
            "url": landing.url,
            "revision": snapshot.head,
            "recommendation": recommendation,
        },
        body=json.dumps(output, indent=2, sort_keys=True),
    )
    output["observation"] = observation["id"]
    return output
