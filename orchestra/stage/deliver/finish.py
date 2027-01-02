"""Write the Outcome and land a Ready or Draft pull request."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.sections import body_section, body_subsections
from orchestra.canon.workspace import Workspace
from orchestra.conductor.landing import gate, land
from orchestra.conductor.landing.github_pr import GitHubClient
from orchestra.conductor.verification.evidence.head_evidence import EvidenceIndex
from orchestra.conductor.verification.review.demo_evidence import DemoEvidenceError
from orchestra.conductor.verification.review.tour_evidence import TourEvidenceError
from orchestra.score.lookups import current_version
from orchestra.score.planning.phase import Phase, current_phase_model
from orchestra.score.planning.phase_contract import (
    OUTCOME_SUBSECTIONS,
    parse_deviations,
    parse_provides,
)
from orchestra.stage.deliver import prompts
from orchestra.stage.deliver.context import JobFailed, Run, require
from orchestra.stage.deliver.evidence import StopReason
from orchestra.tools.errors import OrchestraError
from orchestra.tools.git import Git
from orchestra.tools.github import conclusion_passes

ClientFor = Callable[[Path], GitHubClient]

_MARKER_START = "<!-- orchestra:outcome "
_GLUED_HEADING = re.compile(r"(?<=[^\n#])(## Outcome[ \t]*)$", re.MULTILINE)
_OUTCOME_BLOCK = re.compile(r"^## Outcome[ \t]*$.*?(?=^## |\Z)", re.MULTILINE | re.DOTALL)


class LandFailed(OrchestraError, RuntimeError):
    """The pull request could not be published as asked."""


@dataclass(frozen=True)
class Delivered:
    url: str
    draft: bool
    blocker: str = ""
    merge_commit: str | None = None

    @property
    def blocked(self) -> bool:
        return self.draft or bool(self.blocker)

    @property
    def result(self) -> str:
        if self.draft:
            return "draft"
        if self.blocked:
            return "blocked"
        return "merged" if self.merge_commit else "ready"


def _phase(run: Run) -> Phase:
    phase = current_phase_model(run.phase, run.project.records())
    if phase is None:
        raise JobFailed(f"phase {run.phase!r} not found")
    return phase


def _exit_criteria(run: Run, phase: Phase) -> str:
    if phase.milestone is None:
        return ""
    milestone = current_version("score:milestone", phase.milestone, run.project.records())
    if milestone is None:
        return ""
    return body_section(milestone.get("body") or "", "Exit criteria")


def outcome_section(text: str, phase_body: str = "") -> str:
    """The `## Outcome` of a job reply, without anything around it."""
    section, problems = _outcome_reply(text, phase_body)
    if problems:
        raise JobFailed("\n".join(problems))
    return section


def _outcome_reply(text: str, phase_body: str) -> tuple[str, list[str]]:
    section = body_section(_GLUED_HEADING.sub(r"\n\n\1", text), "Outcome")
    section = section.removesuffix("```").rstrip()
    found = body_subsections(section)
    missing = [name for name in OUTCOME_SUBSECTIONS if name not in found]
    _, deviation_problems = parse_deviations(found.get("Deviations", ""))
    _, provides_problems = parse_provides(phase_body, found.get("Provides", ""))
    problems = [*deviation_problems, *provides_problems]
    if missing:
        problems.insert(0, f"the outcome job left out: {', '.join(missing)}")
    if "Met exit criteria" in found and not found["Met exit criteria"]:
        section = f"{section}\n\nnone"
    return f"## Outcome\n\n{section}\n", problems


def _marker(head: str, blocker: str) -> str:
    digest = hashlib.sha256(blocker.encode()).hexdigest()[:12]
    return f"<!-- orchestra:outcome head={head} blocker={digest} -->"


def _write_outcome(run: Run, blocker: str) -> None:
    """Keep a valid Outcome for the current delivery or one supplied by hand."""
    phase = _phase(run)
    if phase.record["lifecycle_state"] == "done":
        return
    place = run.ready.place
    marker = _marker(Git(place.worktree).head(), blocker)
    written = body_section(phase.body, "Outcome")
    if written and (marker in written or _MARKER_START not in written):
        _, problems = _outcome_reply(phase.body, phase.body)
        if not problems:
            return
    body = _OUTCOME_BLOCK.sub("", phase.body).rstrip()
    prompt = prompts.outcome_prompt(
        body,
        base=place.base,
        diff_stat=Git(place.worktree).text("diff", "--stat", f"{place.base}...HEAD"),
        exit_criteria=_exit_criteria(run, phase),
        blocker=blocker,
    )
    with run.job_group(f"outcome {run.phase}", [place.worktree]):
        route = run.role_route("outcome")
        result = run.job("outcome", run.phase, prompt, place.worktree, route=route)
        require("outcome", run.phase, result)
        section, problems = _outcome_reply(result.final_text, body)
        if problems:
            correction = prompts.outcome_correction(prompt, result.final_text, "\n".join(problems))
            result = run.job(
                "outcome", f"{run.phase}-correction", correction, place.worktree, route=route
            )
            require("outcome", run.phase, result)
            section = outcome_section(result.final_text, body)
    section = section.replace("## Outcome\n", f"## Outcome\n\n{marker}\n", 1)
    run.project.supersede(
        phase.id,
        record_type="score:phase",
        body=f"{body}\n\n{section}",
        transition="in_progress" if phase.record["lifecycle_state"] == "in_progress" else None,
        expected_revision=phase.record["revision"],
    )
    run.progress.event("outcome recorded")


def _land(
    run: Run, workspace: Workspace, client_for: ClientFor, blocker: str
) -> land.LandingResult:
    place = run.ready.place
    run.progress.event(f"landing a {'Draft' if blocker else 'Ready'} pull request")
    return land.land_phase(
        workspace,
        run.phase,
        place.worktree,
        client_for(place.worktree),
        base=place.base,
        remote="origin",
        poll_interval_s=run.settings.poll_interval_s,
        timeout_s=run.settings.job_timeout_s,
        draft=bool(blocker),
        blocker_summary=blocker,
        wait_for_ci=False,
        visual_log=run.progress.directory,
    )


def _failed_checks(result: land.LandingResult) -> str:
    return ", ".join(
        check.name for check in result.checks if not conclusion_passes(check.conclusion)
    )


def _commit_for_a_pull_request(run: Run) -> None:
    place = run.ready.place
    git = Git(place.worktree)
    if git.text("rev-list", "--count", f"{place.base}..HEAD") == "0":
        git.text("commit", "-q", "--allow-empty", "-m", f"chore({run.phase}): record the blocker")


def _demo_seal_blocker(run: Run) -> str:
    place = run.ready.place
    records = run.project.records()
    current = current_phase_model(run.phase, records)
    if current is None:
        raise JobFailed(f"phase {run.phase!r} not found")
    reviewed, _ = gate.evidence_head(EvidenceIndex(records), current, place.worktree, place.base)
    try:
        land.verify_phase_demo_seal(records, run.phase, reviewed, run.progress.directory)
    except DemoEvidenceError as error:
        return f"the demonstration seal does not hold: {error}"
    return ""


def _tour_seal_blocker(run: Run) -> str:
    place = run.ready.place
    records = run.project.records()
    current = current_phase_model(run.phase, records)
    if current is None:
        raise JobFailed(f"phase {run.phase!r} not found")
    reviewed, _ = gate.evidence_head(EvidenceIndex(records), current, place.worktree, place.base)
    try:
        land.verify_phase_tour_seal(records, run.phase, reviewed, run.progress.directory)
    except TourEvidenceError as error:
        return f"the tour seal does not hold: {error}"
    return ""


def finish(run: Run, workspace: Workspace, client_for: ClientFor, blocker: str | None) -> Delivered:
    run.progress.update_run(stage="finish")
    incoming = blocker
    reason: StopReason = "gate"
    if blocker:
        _commit_for_a_pull_request(run)
    _write_outcome(run, blocker or "")
    if not blocker:
        tree = run.ready.place.worktree
        missing = gate.missing_terms(gate.gate_terms(run.project, run.phase, head_worktree=tree))
        if missing:
            blocker = "the phase gate does not hold: " + "; ".join(gate.format_missing(missing))
    if not blocker:
        blocker = _demo_seal_blocker(run)
    if not blocker:
        blocker = _tour_seal_blocker(run)
    if not blocker:
        result = _land(run, workspace, client_for, "")
        if result.result == "pending":
            run.progress.event(f"{result.url}: pull request checks were not awaited")
        if result.result in ("success", "pending", "skipped"):
            return Delivered(result.url, False)
        reason = "land-checks"
        blocker = f"land checks failed: {_failed_checks(result)}"
    if blocker and blocker != incoming:
        run.progress.record_blocked("finish", run.phase, blocker, reason=reason)
    _commit_for_a_pull_request(run)
    tree = run.ready.place.worktree
    if Git(tree).status_porcelain():
        run.progress.event(f"uncommitted work stays in {tree}; the Draft does not include it")
    result = _land(run, workspace, client_for, blocker)
    if result.result == "fail":
        raise LandFailed(f"the Draft pull request failed: {_failed_checks(result)}")
    return Delivered(result.url, True, blocker)
