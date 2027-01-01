from __future__ import annotations

import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable

from orchestra.canon.errors import StoreError
from orchestra.canon.extensions import PluginCatalogError, resolve_plugin, validate_plugin_config
from orchestra.canon.job import refuse_job_write
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents.telemetry import phase_deliver_dir
from orchestra.conductor.landing import gate
from orchestra.conductor.landing.external_comments import render_external_comments
from orchestra.conductor.landing.github_pr import (
    DirtyTreeError,
    GitHubClient,
    GitHubPRError,
    open_pull_request,
    require_clean_tree,
)
from orchestra.conductor.landing.land_levels import run_land_levels
from orchestra.conductor.landing.landing import (
    LANDING,
    describe_phase,
    landing_payload,
    proof_packet,
    pull_request_title,
)
from orchestra.conductor.landing.proof import create_proof_packet, render_proof_body
from orchestra.conductor.landing.proof_summary import ChangeArea, proof_summary
from orchestra.conductor.landing.visual_report import landing_visual_section, publish_visual_report
from orchestra.conductor.verification.evidence.head_evidence import EvidenceIndex
from orchestra.conductor.verification.repair_pass import RepairPass, phase_repair_passes
from orchestra.conductor.verification.review.demo_evidence import verify_demo_seal
from orchestra.conductor.verification.review.tour_evidence import verify_tour_seal
from orchestra.config.project_config import ProjectConfig, load_project_config
from orchestra.score.planning.artifacts import ArtifactError, load_verified_blueprint_artifacts
from orchestra.score.planning.blueprint import (
    blueprint_demonstrations,
    blueprint_tour,
    current_blueprint,
)
from orchestra.score.planning.phase import current_phase_model
from orchestra.tools import Git
from orchestra.tools.errors import OrchestraError


@dataclass(frozen=True)
class LandRequest:
    root: Path
    proof_packet: str
    base: str
    remote: str
    poll_interval_s: float
    timeout_s: float
    config: JsonObject
    title: str = ""
    description: Mapping[str, str] = field(default_factory=lambda: {})
    draft: bool = False
    contract_deviations: tuple[str, ...] = ()
    stabilize_log: str = ""
    blocker_section: str = ""
    visual_section: str = ""
    change_map: tuple[ChangeArea, ...] = ()
    client: GitHubClient | None = None
    wait_for_ci: bool = True


@dataclass(frozen=True)
class LandingCheck:
    name: str
    status: str
    conclusion: str | None


@dataclass(frozen=True)
class LandingResult:
    result: str
    number: int
    url: str
    head_sha: str
    checks: tuple[LandingCheck, ...]
    statuses: tuple[str, ...]
    draft: bool = False

    @property
    def succeeded(self) -> bool:
        return self.result == "success"

    @property
    def exit_code(self) -> int:
        if self.succeeded or (self.draft and self.result == "blocked"):
            return 0
        return 1


@runtime_checkable
class LandAdapter(Protocol):
    def run(self, request: LandRequest) -> LandingResult: ...


class NoneAdapter:
    def run(self, request: LandRequest) -> LandingResult:
        return LandingResult("skipped", 0, "", "", (), (), draft=request.draft)


class GitHubPRAdapter:
    def run(self, request: LandRequest) -> LandingResult:
        if request.client is None:
            raise GitHubPRError("the github-pr adapter needs a gh client")
        try:
            if not request.draft:
                require_clean_tree(request.root)
        except DirtyTreeError as error:
            print(error, file=sys.stderr)
            return LandingResult(
                "fail",
                0,
                "",
                "",
                (LandingCheck("clean work tree", "completed", "failure"),),
                (),
                draft=request.draft,
            )
        result = open_pull_request(
            request.root,
            request.proof_packet,
            base=request.base,
            remote=request.remote,
            poll_interval_s=request.poll_interval_s,
            timeout_s=request.timeout_s,
            title=request.title or None,
            description=request.description,
            draft=request.draft,
            contract_deviations=request.contract_deviations,
            stabilize_log=request.stabilize_log,
            blocker_section=request.blocker_section,
            visual_section=request.visual_section,
            change_map=request.change_map,
            client=request.client,
            wait_for_ci=request.wait_for_ci,
        )
        return LandingResult(
            result=result.result,
            number=result.number,
            url=result.url,
            head_sha=result.head_sha,
            checks=tuple(
                LandingCheck(check.name, check.status, check.conclusion) for check in result.checks
            ),
            statuses=result.statuses,
            draft=result.draft,
        )


def dispatch_land(
    root: Path | str,
    proof_packet: str,
    *,
    base: str,
    remote: str = "origin",
    poll_interval_s: float = 10,
    timeout_s: float = 1800,
    title: str = "",
    description: Mapping[str, str] | None = None,
    draft: bool = False,
    contract_deviations: Sequence[str] = (),
    stabilize_log: str = "",
    blocker_section: str = "",
    visual_section: str = "",
    change_map: Sequence[ChangeArea] = (),
    client: GitHubClient | None = None,
    wait_for_ci: bool = True,
) -> LandingResult:
    project_root = Path(root)
    config: ProjectConfig = load_project_config(project_root)
    if not config.land_configured:
        raise ValueError("land.adapter must be configured before landing")
    try:
        registration = resolve_plugin("conductor.land", config.land_adapter, key="land.adapter")
        validate_plugin_config(
            config.land_adapter,
            registration.descriptor.config_shape,
            config.land_config,
            key="land.config",
        )
        factory = registration.load()
    except PluginCatalogError as exc:
        raise ValueError(str(exc)) from exc
    if not callable(factory):
        raise ValueError(f"landing adapter {config.land_adapter!r} is not constructible")
    adapter = factory()
    if not isinstance(adapter, LandAdapter):
        raise ValueError(f"landing adapter {config.land_adapter!r} has no run method")
    result = _run_adapter(
        adapter,
        LandRequest(
            root=project_root,
            proof_packet=proof_packet,
            base=base,
            remote=remote,
            poll_interval_s=poll_interval_s,
            timeout_s=timeout_s,
            config=dict(config.land_config),
            title=title,
            description=dict(description or {}),
            draft=draft,
            contract_deviations=tuple(contract_deviations),
            stabilize_log=stabilize_log,
            blocker_section=blocker_section,
            visual_section=visual_section,
            change_map=tuple(change_map),
            client=client,
            wait_for_ci=wait_for_ci,
        ),
    )
    if not isinstance(result, LandingResult):
        raise ValueError("landing adapter must return LandingResult")
    if result.result not in ("success", "fail", "blocked", "skipped", "pending"):
        raise ValueError(f"landing adapter returned invalid result: {result.result!r}")
    if not _valid_landing_fields(result):
        raise ValueError("landing adapter returned malformed structured output")
    return result


def _run_adapter(adapter: LandAdapter, request: LandRequest) -> object:
    return adapter.run(request)


def _valid_landing_fields(value: object) -> bool:
    if not isinstance(value, LandingResult):
        return False
    return (
        value.number >= 0
        and _is_string(value.url)
        and _is_string(value.head_sha)
        and all(_is_string(status) for status in value.statuses)
        and all(_is_landing_check(check) for check in value.checks)
    )


def _is_string(value: object) -> bool:
    return isinstance(value, str)


def _is_landing_check(value: object) -> bool:
    return isinstance(value, LandingCheck)


class LandGateError(OrchestraError, RuntimeError):
    def __init__(self, phase: str, lines: Sequence[str]) -> None:
        super().__init__(f"{phase}: " + "; ".join(lines))
        self.phase = phase
        self.lines = tuple(lines)


def render_stabilize_log(passes: Sequence[RepairPass]) -> str:
    """Format recorded `conductor:repair-pass` rounds for the PR body."""
    if not passes:
        return ""
    lines: list[str] = []
    for repair in passes:
        lanes = ", ".join(repair.lanes) if repair.lanes else "none"
        fingerprints = ", ".join(repair.failure_fingerprints) or "none"
        lines.append(
            f"- **Round {repair.round} ({repair.outcome})** — lanes: `{lanes}`; "
            f"failures: `{fingerprints}` — {repair.summary}"
        )
    return "\n".join(lines)


def render_draft_blockers(
    missing: Sequence[gate.Term],
    passes: Sequence[RepairPass],
    *,
    blocker_summary: str = "",
) -> str:
    """Format blocker details and next-step options for a Draft PR."""
    sections: list[str] = []
    if blocker_summary.strip():
        sections.append(blocker_summary.strip())
    if passes:
        latest = passes[-1]
        lines = [
            f"Circuit breaker stopped after round {latest.round} (`{latest.outcome}`).",
            f"- **Unresolved failure fingerprints**: {', '.join(latest.failure_fingerprints) or 'none'}",
            f"- **Last round summary**: {latest.summary}",
        ]
        sections.append("\n".join(lines))
    if missing:
        gate_lines = ["### Unmet Phase Gate Terms", ""]
        gate_lines.extend(f"- {line}" for line in gate.format_missing(missing))
        sections.append("\n".join(gate_lines))
    if not sections:
        return ""
    sections.append(
        "\n".join(
            [
                "### Recommended Options",
                "",
                "- **Amend the Locked Contract** if a requirement contradicts codebase constraints, then resume stabilization.",
                "- **Fix the blocker directly on this branch**, re-run `phase-verify` + independent review, and mark this PR ready.",
                "- **Narrow or defer scope** by splitting the stalled corner into a follow-up phase.",
            ]
        )
    )
    return "\n\n".join(sections)


def detect_contract_deviations(
    work: Path,
    records: Sequence[Record],
    phase: str,
    passes: Sequence[RepairPass],
    explicit: Sequence[str] = (),
    *,
    project: Project | None = None,
) -> tuple[str, ...]:
    """Collect explicit Contract Deviations plus blueprint hash drift or contradiction passes."""
    deviations: list[str] = [item.strip() for item in explicit if item.strip()]
    blueprint = current_blueprint(records, phase)
    if blueprint is not None:
        try:
            load_verified_blueprint_artifacts(work, blueprint, project=project)
        except ArtifactError as exc:
            if blueprint.artifact_pins or blueprint.artifacts:
                raise ValueError(str(exc)) from exc
            deviations.append(f"Blueprint contract/artifact drift detected: {exc}")
    for repair in passes:
        if repair.outcome == "contract-contradiction":
            deviations.append(f"Round {repair.round} contract contradiction: {repair.summary}")
    return tuple(dict.fromkeys(deviations))


def verify_phase_demo_seal(
    records: Sequence[Record], phase: str, reviewed: str, log_dir: Path
) -> None:
    """Raise DemoEvidenceError when the blueprint declares demonstrations that the review does not seal."""
    blueprint = current_blueprint(records, phase)
    if blueprint is not None and blueprint_demonstrations(blueprint.contract) is not None:
        verify_demo_seal(log_dir, reviewed)


def verify_phase_tour_seal(
    records: Sequence[Record], phase: str, reviewed: str, log_dir: Path
) -> None:
    """Raise TourEvidenceError when the blueprint declares UI scenarios that the review does not seal."""
    blueprint = current_blueprint(records, phase)
    if blueprint is not None and blueprint_tour(blueprint.contract) is not None:
        verify_tour_seal(log_dir, reviewed)


def land_phase(
    workspace: Workspace,
    phase: str,
    work: Path,
    client: GitHubClient,
    *,
    base: str,
    remote: str,
    poll_interval_s: float,
    timeout_s: float,
    draft: bool = False,
    blocker_summary: str = "",
    contract_deviations: Sequence[str] = (),
    wait_for_ci: bool = True,
    visual_log: Path | None = None,
) -> LandingResult:
    """Gate a phase, land a Ready or Draft PR from `work`, and record the landing."""
    if not draft and blocker_summary.strip():
        raise ValueError("blocker_summary requires draft=True")
    project = workspace.open()
    refuse_job_write(project.store_path)
    missing = gate.missing_terms(gate.gate_terms(project, phase, head_worktree=work, base=base))
    if missing and not draft:
        raise LandGateError(phase, gate.format_missing(missing))
    records = project.records()
    current = current_phase_model(phase, records)
    if current is None:
        raise StoreError(f"unknown record: no score:phase with subject {phase!r}")
    head = Git(work).head()
    reviewed, _ = gate.evidence_head(EvidenceIndex(records), current, work, base)
    log_dir = visual_log if visual_log is not None else phase_deliver_dir(work, phase)
    if not draft:
        verify_phase_demo_seal(records, phase, reviewed, log_dir)
        verify_phase_tour_seal(records, phase, reviewed, log_dir)
    report = publish_visual_report(
        project,
        work,
        phase,
        base,
        log_dir,
        reviewed=None if draft else reviewed,
    )
    visual_section = landing_visual_section(work, report)
    passes = phase_repair_passes(records, phase)
    stabilize_log = render_stabilize_log(passes)
    deviations = detect_contract_deviations(
        work, records, phase, passes, contract_deviations, project=project
    )
    change_map = proof_summary(
        records,
        current,
        worktree=work,
        head=head,
        base=base,
        deviations=deviations,
        store=project.project_root,
    ).change_map

    packet = proof_packet(records, current, head)
    blueprint = current_blueprint(records, phase)
    blocker_section = (
        render_draft_blockers(missing, passes, blocker_summary=blocker_summary) if draft else ""
    )
    if draft:
        if blueprint is not None and blocker_section:
            body = render_proof_body(
                records,
                work,
                current,
                store=project.project_root,
                head=head,
                base=base,
                missing=missing,
                deviations=deviations,
                draft=True,
            )
        else:
            stored = packet.record.get("body") if packet is not None else ""
            body = stored if isinstance(stored, str) else ""
        effort = packet.effort if packet is not None else current.effort
        result = dispatch_land(
            work,
            body,
            base=base,
            remote=remote,
            poll_interval_s=poll_interval_s,
            timeout_s=timeout_s,
            title=pull_request_title(current.record),
            description=describe_phase(current.record),
            draft=True,
            contract_deviations=deviations,
            stabilize_log=stabilize_log,
            blocker_section=blocker_section,
            visual_section=visual_section,
            change_map=change_map,
            client=client,
        )
        return _record_landing(project, phase, effort, result)

    external = render_external_comments(records, phase)
    stale_comments = bool(external and packet and external not in (packet.record.get("body") or ""))
    if (packet is None or stale_comments) and blueprint is not None:
        packet = create_proof_packet(
            project, work, current, head=head, base=base, deviations=deviations
        )
    if packet is None:
        raise ValueError(f"no proof packet for phase {phase!r} at HEAD {head}")
    body = packet.record.get("body")
    if not isinstance(body, str):
        raise ValueError("phase proof packet has no body")
    failed = run_land_levels(project, work, phase, head, packet.effort or "", base=base)
    if failed:
        result = LandingResult(
            "fail",
            0,
            "",
            head,
            tuple(LandingCheck(name, "completed", "failure") for name in failed),
            (),
        )
        return _record_landing(project, phase, packet.effort, result)
    result = dispatch_land(
        work,
        body,
        base=base,
        remote=remote,
        poll_interval_s=poll_interval_s,
        timeout_s=timeout_s,
        title=pull_request_title(current.record),
        description=describe_phase(current.record),
        draft=False,
        contract_deviations=deviations,
        stabilize_log=stabilize_log,
        visual_section=visual_section,
        change_map=change_map,
        client=client,
        wait_for_ci=wait_for_ci,
    )
    return _record_landing(project, phase, packet.effort, result)


def _record_landing(
    project: Project, phase: str, effort: str | None, result: LandingResult
) -> LandingResult:
    if result.result != "skipped":
        project.create(
            record_type=LANDING,
            subject=phase,
            payload=landing_payload(
                phase,
                result.number,
                result.url,
                result.head_sha,
                result.result,
                effort,
            ),
        )
    return result
