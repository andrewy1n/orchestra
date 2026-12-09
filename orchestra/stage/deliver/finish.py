"""Write the Outcome and land a Ready or Draft pull request."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.sections import body_section, body_subsections
from orchestra.canon.workspace import Workspace
from orchestra.conductor.landing import gate, land
from orchestra.conductor.landing.github_pr import GitHubClient
from orchestra.score.lookups import current_version
from orchestra.score.planning.phase import Phase, current_phase_model
from orchestra.stage.deliver import prompts
from orchestra.stage.deliver.context import Run, require
from orchestra.stage.deliver.runner import JobFailed
from orchestra.tools.git import Git

ClientFor = Callable[[Path], GitHubClient]

_SUBSECTIONS = ("Landed", "Deviations", "Deferred", "Met exit criteria")


class LandFailed(RuntimeError):
    """The pull request could not be published as asked."""


@dataclass(frozen=True)
class Delivered:
    url: str
    draft: bool
    blocker: str = ""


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


def outcome_section(text: str) -> str:
    """The `## Outcome` of a job reply, without anything around it."""
    section = body_section(text, "Outcome").removesuffix("```").rstrip()
    missing = [name for name in _SUBSECTIONS if name not in body_subsections(section)]
    if missing:
        raise JobFailed(f"the outcome job left out: {', '.join(missing)}")
    return f"## Outcome\n\n{section}\n"


def _write_outcome(run: Run, blocker: str) -> None:
    phase = _phase(run)
    if body_section(phase.body, "Outcome"):
        return
    place = run.ready.place
    prompt = prompts.outcome_prompt(
        phase.body,
        base=place.base,
        diff_stat=Git(place.worktree).text("diff", "--stat", f"{place.base}...HEAD"),
        exit_criteria=_exit_criteria(run, phase),
        blocker=blocker,
    )
    result = require("outcome", run.phase, run.job("outcome", run.phase, prompt, place.worktree))
    run.project.supersede(
        phase.id,
        record_type="score:phase",
        body=f"{phase.body.rstrip()}\n\n{outcome_section(result.final_text)}",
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
    )


def _failed_checks(result: land.LandingResult) -> str:
    return ", ".join(check.name for check in result.checks if check.conclusion != "success")


def _commit_for_a_pull_request(run: Run) -> None:
    place = run.ready.place
    git = Git(place.worktree)
    if git.text("rev-list", "--count", f"{place.base}..HEAD") == "0":
        git.text("commit", "-q", "--allow-empty", "-m", f"chore({run.phase}): record the blocker")


def finish(run: Run, workspace: Workspace, client_for: ClientFor, blocker: str | None) -> Delivered:
    _write_outcome(run, blocker or "")
    if not blocker:
        tree = run.ready.place.worktree
        missing = gate.missing_terms(gate.gate_terms(run.project, run.phase, head_worktree=tree))
        if missing:
            blocker = "the phase gate does not hold: " + "; ".join(gate.format_missing(missing))
    if not blocker:
        result = _land(run, workspace, client_for, "")
        if result.result in ("success", "skipped"):
            return Delivered(result.url, False)
        if result.number:
            raise LandFailed(f"{result.url} is open, but it failed: {_failed_checks(result)}")
        blocker = f"land checks failed: {_failed_checks(result)}"
    _commit_for_a_pull_request(run)
    result = _land(run, workspace, client_for, blocker)
    if result.result == "fail":
        raise LandFailed(f"the Draft pull request failed: {_failed_checks(result)}")
    return Delivered(result.url, True, blocker)
