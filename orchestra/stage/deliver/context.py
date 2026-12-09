"""What every stage of one deliver run shares."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from orchestra.canon.project import Project
from orchestra.canon.project_config import DeliverSettings
from orchestra.conductor.cli.wave_commands import BriefRenderer
from orchestra.conductor.verification.review.repair_brief import ArchitectureContext
from orchestra.score.lookups import live_work_items
from orchestra.score.planning.work_item import WorkItem, read_work_item
from orchestra.stage.deliver.preflight import Ready
from orchestra.stage.deliver.progress import Progress
from orchestra.stage.deliver.runner import AgentJob, JobFailed, JobResult, JobRole, JobRunner


@dataclass(frozen=True)
class Run:
    project: Project
    ready: Ready
    runner: JobRunner
    settings: DeliverSettings
    progress: Progress
    render_brief: BriefRenderer
    architecture_context: ArchitectureContext

    @property
    def phase(self) -> str:
        return self.ready.phase.subject

    def items(self) -> list[WorkItem]:
        records = live_work_items(self.phase, self.project.records())
        return sorted(map(read_work_item, records), key=lambda item: item.subject)

    def job(
        self,
        role: JobRole,
        name: str,
        prompt: str,
        cwd: Path,
        extra_dirs: Sequence[Path] = (),
    ) -> JobResult:
        prompt_file = self.progress.file(f"{role}-{name}.md", prompt)
        self.progress.event(f"{role} {name}: job started")
        job = AgentJob(role, prompt_file, cwd, self.settings.job_timeout_s, tuple(extra_dirs))
        result = self.runner.run(job)
        outcome = "failed" if result.is_error else "finished"
        self.progress.event(f"{role} {name}: job {outcome} in {result.duration_s:.0f}s")
        self.progress.detail(
            f"{role} {name}: tokens {result.tokens_total}, cost {result.cost_usd}",
            result.final_text,
        )
        return result


def require(role: JobRole, name: str, result: JobResult) -> JobResult:
    if result.is_error:
        raise JobFailed(f"{role} job for {name} failed: {result.final_text}")
    return result
