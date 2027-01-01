"""What every stage of one deliver run shares."""

from __future__ import annotations

import time
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal

from orchestra.canon.derive import attach_derived_all
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.agents import (
    READ_ONLY_ROLES,
    AgentJob,
    AgentResult,
    JobRole,
)
from orchestra.conductor.agents.telemetry import JobEndEntry, JobStartEntry
from orchestra.conductor.cli.wave_commands import BriefRenderer
from orchestra.conductor.landing.work_commit import has_work, stage_work, staged_store_paths
from orchestra.conductor.phases.progress.close import task_worktrees
from orchestra.conductor.verification.levels import budget
from orchestra.conductor.verification.review.repair_brief import ArchitectureContext
from orchestra.config.project_config import DeliverSettings, load_project_config
from orchestra.score.lookups import live_work_items, record_order
from orchestra.score.planning.work_item import WorkItem, read_work_item
from orchestra.stage.deliver.dev_session import JobDevSession, SessionError
from orchestra.stage.deliver.guard import (
    Snapshot,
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
from orchestra.stage.deliver.progress import (
    Progress,
    excerpt_text,
    json_object,
    json_strings,
    now_text,
)
from orchestra.stage.deliver.routing import (
    Claim,
    JobRoute,
    NoRunner,
    RoutedResult,
    Router,
    can_serve,
    moved_up,
    role_route,
    task_route,
)
from orchestra.tools.errors import OrchestraError, ToolError
from orchestra.tools.git import Git


class JobFailed(OrchestraError, RuntimeError):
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
    merge_timeout_s: int
    _group_checks: list[Callable[[], list[str]]] = field(default_factory=list)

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

    def role_route(
        self,
        role: Literal["repair", "review", "outcome", "triage", "tour"],
        needs: frozenset[str] = frozenset(),
    ) -> JobRoute:
        return role_route(self.router.settings, role, needs)

    def can_serve(self, route: JobRoute) -> bool:
        return can_serve(self.router.settings, route, self.router.flags)

    def moved_up(self, route: JobRoute, reason: str) -> JobRoute:
        return moved_up(self.router.settings, route, reason, self.router.flags)

    @contextmanager
    def job_group(self, name: str, roots: Sequence[Path]) -> Generator[None]:
        """Fail when the jobs inside change an unowned worktree or a record of this phase."""
        place = self.ready.place
        owned = {root.resolve() for root in roots}
        watched = (
            {
                root: snapshot(root, follows_pull=root == place.repo)
                for root in unique_roots(
                    (place.repo, place.worktree, *task_worktrees(place, self.phase))
                )
                if root.resolve() not in owned
            }
            if self.settings.sandbox == "off"
            else {}
        )
        records = phase_records(self.project.records(), self.phase)

        def broken() -> list[str]:
            found: list[str] = []
            for root, before in watched.items():
                change = change_since(root, before)
                if change.moves or change.paths:
                    found.append(f"an unowned worktree changed while {name} jobs ran {change}")
            after = phase_records(self.project.records(), self.phase)
            if changed := changed_records(records, after):
                found.append(
                    f"{name} jobs ran while records of phase {self.phase} changed: "
                    f"{', '.join(changed)}"
                )
            return found

        failures: list[str] = []
        self._group_checks.append(broken)
        try:
            yield
        except UnsafeJob as error:
            failures.append(str(error))
            raise
        finally:
            self._group_checks.remove(broken)
            failures += [found for found in broken() if not any(found in old for old in failures)]
            if failures:
                raise UnsafeJob("\n".join(failures))

    def _check_before_retry(self) -> None:
        if failures := [found for broken in self._group_checks for found in broken()]:
            raise UnsafeJob("\n".join(failures))

    @contextmanager
    def parallel_group(self, name: str, jobs: Sequence[Sequence[Path]]) -> Generator[Workplaces]:
        """Run parallel jobs directly when sandboxed, or in private copies when sandbox is off."""
        roots = unique_roots(root for job in jobs for root in job)
        if self.settings.sandbox != "off" or len(jobs) < 2:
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
        members: Sequence[str] = (),
    ) -> RoutedResult:
        """Run a job, again on another runner after each runner fault."""
        loop = JobLoop(
            self.router,
            self.settings,
            self.progress,
            self.phase,
            self._check_before_retry,
            trusted_base=self.ready.place.base,
        )
        return loop.run(role, name, prompt, cwd, extra_dirs, route=route, members=members)


@dataclass(frozen=True)
class JobLoop:
    """Run one agent job and retry it on the next runner after a runner fault."""

    router: Router
    settings: DeliverSettings
    progress: Progress
    phase: str
    check_before_retry: Callable[[], None] = lambda: None
    attempt_limit: int | None = None
    include_ignored: bool = False
    trusted_base: str | None = None

    def run(
        self,
        role: JobRole,
        name: str,
        prompt: str,
        cwd: Path,
        extra_dirs: Sequence[Path] = (),
        *,
        route: JobRoute,
        members: Sequence[str] = (),
    ) -> RoutedResult:
        if role == "batch" and not members:
            raise ValueError("a batch job needs members")
        read_only = role in READ_ONLY_ROLES
        tools = "read-only" if read_only else "edit"
        allowed_paths = () if read_only or role == "tour" else ("**",)
        session = JobDevSession(
            f"{role}-{name}",
            (cwd, *extra_dirs),
            tools=tools,
            trusted_base=self.trusted_base,
            require_confine=True,
        )
        try:
            session.open()
        except SessionError as error:
            raise JobFailed(str(error)) from error
        prompt = session.prompt(prompt)
        prompt_file = self.progress.file(f"{role}-{name}.md", prompt)
        self.progress.event(f"{role} {name}: job started")
        job = AgentJob(
            role=role,
            prompt_file=prompt_file,
            cwd=cwd,
            extra_dirs=tuple(extra_dirs),
            allowed_paths=allowed_paths,
            tools=tools,
            model=None,
            timeout_s=self.settings.job_timeout_s,
            transcript_file=prompt_file.with_suffix(".transcript"),
            sandbox=self.settings.sandbox != "off",
            sandbox_writable_paths=(
                *tuple(Path(path).expanduser() for path in self.settings.sandbox_writable_paths),
                *session.writable_paths(),
            ),
            extra_env={**session.environment(), **self._pytest_limit(role, cwd)},
            launch=session.peers,
        )
        try:
            roots = unique_roots((cwd, *job.extra_dirs))
            before: list[tuple[Path, Snapshot]] = []
            failed: list[str] = []
            result: RoutedResult | None = None
            while True:
                claim = self.router.claim(
                    route,
                    failed,
                    self.progress.event,
                    phase=self.phase,
                    role=role,
                    task=name,
                    members=members,
                )
                if isinstance(claim, NoRunner):
                    if result is None:
                        raise claim
                    self.progress.event(f"{role} {name}: {claim}")
                    break
                for move in claim.pick.tier_moves:
                    self.progress.event(f"{role} {name}: tier {move}")
                before = before or [
                    (root, snapshot(root, include_ignored=self.include_ignored)) for root in roots
                ]
                if failed:
                    transcript = prompt_file.with_suffix(f".{len(failed) + 1}.transcript")
                    job = replace(job, transcript_file=transcript)
                result = self._attempt(name, claim, job, roots, tuple(members))
                if result.error_kind == "none" or len(failed) + 1 == self.attempt_limit:
                    break
                self.check_before_retry()
                failed.append(result.runner)
                self.progress.event(
                    f"{role} {name}: runner {result.runner} fault {result.error_kind}"
                )
            changes = [change_since(root, start) for root, start in before]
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
        finally:
            cleanup = session.close()
            if cleanup:
                self.progress.event(f"{role} {name}: preview cleanup failed: {'; '.join(cleanup)}")
        if cleanup:
            raise JobFailed("preview cleanup failed: " + "; ".join(cleanup))
        return result

    def _pytest_limit(self, role: JobRole, cwd: Path) -> dict[str, str]:
        if role not in ("build", "batch", "fix"):
            return {}
        commands: list[tuple[str, str | None]] = []
        if self.settings.builder_checks:
            checks = load_project_config(cwd).checks
            for check_id in self.settings.builder_checks:
                check = checks[check_id]
                if check.command is not None:
                    commands.append((check.command, check.cwd))
        return {budget.JOB_PYTEST_PATHS: budget.job_pytest_paths(cwd, commands)}

    def _attempt(
        self,
        name: str,
        claim: Claim,
        job: AgentJob,
        roots: Sequence[Path],
        members: tuple[str, ...],
    ) -> RoutedResult:
        before = [(root, snapshot(root, include_ignored=self.include_ignored)) for root in roots]
        prompt_name, transcript_name = job.prompt_file.name, job.transcript_file.name
        self._record_start(name, claim, job, prompt_name, transcript_name, members)
        started = time.monotonic()
        try:
            try:
                result = self.router.run(claim, job)
            except (Exception, KeyboardInterrupt) as error:
                failed = RoutedResult(
                    status="error",
                    error_kind="none" if isinstance(error, KeyboardInterrupt) else "crash",
                    final_text=f"{type(error).__name__}: {error}",
                    runner=claim.pick.runner.name,
                    model=claim.pick.runner.model,
                    duration_s=time.monotonic() - started,
                    pick=claim.pick,
                )
                self._record_end(name, claim, job, failed, prompt_name, transcript_name, members)
                raise
            self._record_end(name, claim, job, result, prompt_name, transcript_name, members)
        finally:
            try:
                changes = [change_since(root, start) for root, start in before]
            except (OSError, ToolError) as error:
                raise UnsafeJob(
                    f"{job.role} {name}: cannot inspect job changes: {error}"
                ) from error
            if broken := [
                str(change)
                for change in changes
                if change.moves or outside(change.paths, job.allowed_paths)
            ]:
                rule = "a read-only job" if job.tools == "read-only" else "a job"
                raise UnsafeJob(
                    f"{job.role} {name}: {rule} broke the safety rules {'; '.join(broken)}"
                )
        return result

    def _record_start(
        self,
        name: str,
        claim: Claim,
        job: AgentJob,
        prompt_name: str,
        transcript_name: str,
        members: tuple[str, ...],
    ) -> None:
        runner = claim.pick.runner.name
        self.progress.job_start(
            JobStartEntry(
                job_id=claim.ticket,
                at=now_text(),
                role=job.role,
                name=name,
                runner=runner,
                model=claim.pick.runner.model,
                prompt_file=prompt_name,
                transcript_file=transcript_name,
                members=members,
            )
        )
        fields = json_object(
            point="start",
            role=job.role,
            runner=runner,
            job_id=claim.ticket,
            prompt_file=prompt_name,
            transcript_file=transcript_name,
        )
        if claim.pick.runner.model is not None:
            fields["model"] = claim.pick.runner.model
        if members:
            fields["members"] = json_strings(members)
        self.progress.structured_event(
            "JOB",
            f"{job.role} {name}: started on {runner}",
            group=job.role,
            scope=name,
            fields=fields,
        )

    def _record_end(
        self,
        name: str,
        claim: Claim,
        job: AgentJob,
        result: RoutedResult,
        prompt_name: str,
        transcript_name: str,
        members: tuple[str, ...],
    ) -> None:
        self.progress.job_end(
            JobEndEntry(
                role=job.role,
                name=name,
                runner=result.runner,
                status=result.status,
                error_kind=result.error_kind,
                duration_s=result.duration_s,
                pool=result.pick.pool,
                policy=result.pick.policy,
                dropped=result.pick.dropped,
                tier_moves=result.pick.tier_moves,
                job_id=claim.ticket,
                at=now_text(),
                model=result.model,
                prompt_file=prompt_name,
                transcript_file=transcript_name,
                tokens_total=result.tokens_total,
                cost_usd=result.cost_usd,
                members=members,
            )
        )
        end_fields = json_object(
            point="end",
            role=job.role,
            runner=result.runner,
            status=result.status,
            error_kind=result.error_kind,
            job_id=claim.ticket,
            prompt_file=prompt_name,
            transcript_file=transcript_name,
        )
        if members:
            end_fields["members"] = json_strings(members)
        stats: JsonObject = {}
        if result.cost_usd is not None:
            stats["cost_usd"] = result.cost_usd
        if result.tokens_total is not None:
            stats["tokens_total"] = result.tokens_total
        self.progress.structured_event(
            "JOB",
            f"{job.role} {name}: {result.status} on {result.runner}",
            group=job.role,
            scope=name,
            issue=None if result.status == "ok" else result.error_kind,
            excerpt=None if result.status == "ok" else excerpt_text(result.final_text),
            stats=json_object(**stats) if stats else None,
            fields=end_fields,
        )

        if result.error_kind != "none":
            fault_fields = json_object(
                runner=result.runner,
                error_kind=result.error_kind,
                role=job.role,
                job_id=claim.ticket,
            )
            if members:
                fault_fields["members"] = json_strings(members)
            self.progress.structured_event(
                "FAULT",
                f"{job.role} {name}: runner {result.runner} fault {result.error_kind}",
                group=job.role,
                scope=name,
                issue=result.error_kind,
                owner="runner",
                excerpt=excerpt_text(result.final_text),
                fields=fault_fields,
            )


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
