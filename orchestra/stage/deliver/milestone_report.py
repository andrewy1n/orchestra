"""Build and publish the final milestone pull request."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from orchestra.canon.types import Record
from orchestra.conductor.verification.path_match import is_protected
from orchestra.config.project_config import load_project_config_at_revision
from orchestra.score.planning.milestone import (
    exit_criteria,
    milestone_facts,
    phase_outcome,
    section_entries,
)
from orchestra.score.planning.phase import Phase
from orchestra.stage.deliver.milestone_schedule import ScheduleSummary
from orchestra.tools import Git
from orchestra.tools.github import GitHubPullRequestDetails
from orchestra.tuner.catalog.scope import paths_in_scope


@runtime_checkable
class FinalClient(Protocol):
    def find_pull_request(self, head: str) -> tuple[int, str] | None: ...
    def create_pull_request(
        self, head: str, base: str, title: str, body: str, *, draft: bool = False
    ) -> tuple[int, str]: ...
    def update_pull_request(self, number: int, title: str, body: str) -> None: ...


@runtime_checkable
class _PullRequestState(Protocol):
    def pull_request_details(self, number: int) -> GitHubPullRequestDetails: ...
    def set_pull_request_draft(self, number: int, *, draft: bool) -> None: ...


@dataclass(frozen=True)
class CompletedPhase:
    phase: Phase
    url: str
    commit: str


def render(
    repo: Path,
    milestone: Record,
    completed: Sequence[CompletedPhase],
    *,
    schedule: ScheduleSummary | None = None,
    chain: Sequence[str] = (),
) -> str:
    config = load_project_config_at_revision(repo, "origin/main")
    git = Git(repo)
    phases: list[str] = []
    trust: list[str] = []
    ui: list[str] = []
    deviations: list[str] = []
    patterns = list(config.trust_surface_paths)
    visual = config.review.visual
    for item in completed:
        phase = item.phase
        phases.append(f"- [{phase.title}]({item.url}) · `{item.commit}`")
        paths = git.changed_paths(f"{item.commit}^1", item.commit)
        trust.extend(
            f"- {phase.subject} · `{path}`" for path in paths if is_protected(path, patterns)
        )
        if visual is not None:
            ui.extend(
                f"- {phase.subject} · `{path}`"
                for path in paths_in_scope(config.checks[visual.check].scope, paths)
            )
        if (outcome := phase_outcome(phase.body)) is not None:
            deviations.extend(
                f"- {phase.subject} · {entry}" for entry in section_entries(outcome.deviations)
            )
    criteria = [
        f"- [{'x' if item.met else ' '}] {item.text}"
        for item in exit_criteria(
            milestone.get("body") or "", (item.phase.body for item in completed)
        )
    ]
    sections = [
        ("Phases", phases),
        ("Trust surface", trust),
        ("UI changes", ui),
        ("Deviations", deviations),
        ("Exit criteria", criteria),
    ]
    if schedule is not None and schedule.parallel > 1:
        chain_text = " -> ".join(chain or (item.phase.subject for item in completed)) or "none"
        waits = schedule.file_waits
        ordered = [
            *[item.phase.subject for item in completed],
            *(
                slug
                for slug in sorted(waits)
                if slug not in {item.phase.subject for item in completed}
            ),
        ]
        wait_lines = [f"- {slug}: {waits.get(slug, 0.0):.2f} s" for slug in dict.fromkeys(ordered)]
        schedule_lines = [
            f"Longest chain: {chain_text}",
            f"Peak active: {schedule.peak_active}",
            "File waits:",
            *wait_lines,
        ]
        sections.append(("Schedule", schedule_lines))
    return "\n\n".join(
        f"## {heading}\n\n" + "\n".join(lines or ["None."]) for heading, lines in sections
    )


def publish(client: FinalClient, branch: str, milestone: Record, body: str) -> str:
    title = milestone_facts(milestone).title
    if (existing := client.find_pull_request(branch)) is not None:
        number, url = existing
        if isinstance(client, _PullRequestState):
            pull = client.pull_request_details(number)
            if pull.base_branch != "main":
                raise ValueError(f"{url} targets {pull.base_branch}; expected main")
            if pull.is_draft:
                client.set_pull_request_draft(number, draft=False)
        client.update_pull_request(number, title, body)
        return url
    _, url = client.create_pull_request(branch, "main", title, body)
    return url
