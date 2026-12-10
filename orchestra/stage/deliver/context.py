"""What every stage of one deliver run shares."""

from __future__ import annotations

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from orchestra.canon.derive import attach_derived_all
from orchestra.canon.project import Project
from orchestra.canon.project_config import DeliverSettings
from orchestra.canon.types import Record
from orchestra.conductor.agents import (
    READ_ONLY_ROLES,
    AgentJob,
    AgentResult,
    JobRole,
)
from orchestra.conductor.cli.wave_commands import BriefRenderer
from orchestra.conductor.landing.work_commit import has_work, stage_work, staged_store_paths
from orchestra.conductor.phases.progress.close import task_worktrees
from orchestra.conductor.verification.review.repair_brief import ArchitectureContext
from orchestra.score.lookups import live_work_items, record_order
from orchestra.score.planning.work_item import WorkItem, read_work_item
from orchestra.stage.deliver.guard import (
    UnsafeJob,
    change_since,
    changed_records,
    outside,
    phase_records,
    snapshot,
    unique_roots,
)
from orchestra.stage.deliver.preflight import Ready
from orchestra.stage.deliver.private_copies import Workplaces, bring_back, make_copy
from orchestra.stage.deliver.progress import Progress
from orchestra.stage.deliver.routing import JobRoute, RoutedResult, Router, role_route, task_route
from orchestra.tools.git import Git


class JobFailed(RuntimeError):
    """The runner could not finish a job; a later run may."""


@dataclass(frozen=True)
class Run:
    project: Project
    ready: Ready
    router: Router
    settings: DeliverSettings
    progress: Progress
    render_brief: BriefRenderer
    architecture_context: ArchitectureContext

    @property
    def phase(self) -> str:
        return self.ready.phase.subject

    def ordered_records(self) -> list[Record]:
        """Oldest first; plain `records()` cannot order two writes of one second."""
        records = self.project.records()
        return sorted(attach_derived_all(records, self.project.derived(records)), key=record_order)

    def records_since_the_blueprint(self) -> list[Record]:
        """A blocker older than the current blueprint belongs to an earlier contract."""
        records = self.ordered_records()
        blueprint = self.ready.blueprint.record["id"]
        planned = next(index for index, record in enumerate(records) if record["id"] == blueprint)
        return records[planned + 1 :]

    def items(self) -> list[WorkItem]:
        records = live_work_items(self.phase, self.project.records())
        return sorted(map(read_work_item, records), key=lambda item: item.subject)

    def task_route(self, item: WorkItem) -> JobRoute:
        return task_route(self.router.settings, item)

    def role_route(self, role: Literal["repair", "review", "outcome"]) -> JobRoute:
        return role_route(self.router.settings, role)

    @contextmanager
    def job_group(self, name: str, roots: Sequence[Path]) -> Generator[None]:
        """Fail when the jobs inside change an unowned worktree or a record of this phase."""
        place = self.ready.place
        owned = {root.resolve() for root in roots}
        watched = {
            root: snapshot(root)
            for root in unique_roots(
                (place.repo, place.worktree, *task_worktrees(place, self.phase))
            )
            if root.resolve() not in owned
        }
        records = phase_records(self.project.records(), self.phase)
        failures: list[str] = []
        try:
            yield
        except UnsafeJob as error:
            failures.append(str(error))
            raise
        finally:
            for root, before in watched.items():
                change = change_since(root, before)
                if change.moves or change.paths:
                    failures.append(f"an unowned worktree changed while {name} jobs ran {change}")
            after = phase_records(self.project.records(), self.phase)
            if changed := changed_records(records, after):
                failures.append(
                    f"{name} jobs ran while records of phase {self.phase} changed: "
                    f"{', '.join(changed)}"
                )
            if failures:
                raise UnsafeJob("\n".join(failures))

    @contextmanager
    def parallel_group(self, name: str, jobs: Sequence[Sequence[Path]]) -> Generator[Workplaces]:
        """Run several jobs in private copies; bring their work back when the group is safe."""
        roots = unique_roots(root for job in jobs for root in job)
        if len(jobs) < 2:
            with self.job_group(name, roots):
                yield Workplaces()
            return
        place = self.ready.place
        copies = [make_copy(place.repo, root, place.base) for root in roots]
        try:
            with self.job_group(name, ()):
                yield Workplaces(copies)
        except UnsafeJob as error:
            kept = ", ".join(str(copy.path) for copy in copies)
            raise UnsafeJob(f"{error}\nthe work of these jobs stays in {kept}") from error
        except BaseException:
            bring_back(copies)
            raise
        bring_back(copies)

    def job(
        self,
        role: JobRole,
        name: str,
        prompt: str,
        cwd: Path,
        extra_dirs: Sequence[Path] = (),
        *,
        route: JobRoute,
    ) -> RoutedResult:
        prompt_file = self.progress.file(f"{role}-{name}.md", prompt)
        self.progress.event(f"{role} {name}: job started")
        read_only = role in READ_ONLY_ROLES
        job = AgentJob(
            role=role,
            prompt_file=prompt_file,
            cwd=cwd,
            extra_dirs=tuple(extra_dirs),
            allowed_paths=() if read_only else ("**",),
            tools="read-only" if read_only else "edit",
            model=None,
            timeout_s=self.settings.job_timeout_s,
            transcript_file=prompt_file.with_suffix(".transcript"),
        )
        roots = unique_roots((cwd, *job.extra_dirs))
        before = [(root, snapshot(root)) for root in roots]
        try:
            result = self.router.run(route, job)
            self.progress.job(
                {
                    "role": role,
                    "name": name,
                    "status": result.status,
                    "error_kind": result.error_kind,
                    "runner": result.runner,
                    "model": result.model,
                    "tokens_total": result.tokens_total,
                    "cost_usd": result.cost_usd,
                    "duration_s": result.duration_s,
                    **result.pick.record(),
                }
            )
        finally:
            changes = [change_since(root, start) for root, start in before]
            if broken := [
                str(change)
                for change in changes
                if change.moves or outside(change.paths, job.allowed_paths)
            ]:
                rule = "a read-only job" if read_only else "a job"
                raise UnsafeJob(f"{role} {name}: {rule} broke the safety rules {'; '.join(broken)}")
        result = replace(
            result,
            files_changed=[
                path if change.root == cwd else str(change.root / path)
                for change in changes
                for path in change.paths
            ],
        )
        outcome = "finished" if result.status == "ok" else "failed"
        self.progress.event(f"{role} {name}: job {outcome} in {result.duration_s:.0f}s")
        self.progress.detail(
            f"{role} {name}: tokens {result.tokens_total}, cost {result.cost_usd}",
            result.final_text,
        )
        return result


def commit_tree(root: Path, message: str) -> str:
    """Commit a worktree; return why it could not, else an empty string."""
    git = Git(root)
    if staged := staged_store_paths(git):
        return f"unstage the store files with `git restore --staged`: {', '.join(staged)}"
    if not has_work(git):
        return ""
    if refusal := stage_work(git):
        return refusal
    committed = git.run("commit", "-q", "-m", message)
    if committed.returncode != 0:
        return f"commit failed: {committed.stderr.strip() or committed.stdout.strip()}"
    return ""


def failure_text(result: AgentResult) -> str:
    return f"error kind {result.error_kind}: {result.final_text}"


def require(role: JobRole, name: str, result: AgentResult) -> AgentResult:
    if result.status != "ok":
        raise JobFailed(f"{role} job for {name} failed with {failure_text(result)}")
    return result
