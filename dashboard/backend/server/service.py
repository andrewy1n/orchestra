"""Read and write surface for the web dashboard FastAPI app."""

from __future__ import annotations

import contextlib
import hashlib
import sys
import threading
from collections.abc import Callable, Generator
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING, TypeVar

import orchestra.views.read.records as records
import orchestra.views.read.store as store
from dashboard.backend import (
    architecture,
    areas,
    hub,
    ideas,
    product,
    repairs,
)
from dashboard.backend.artifact import ServedArtifact, load_artifact, load_artifact_revision
from dashboard.backend.phase import load_phase_detail
from dashboard.backend.server import schemas
from dashboard.backend.server.pull_requests import PhaseReviewCache
from dashboard.backend.shipped import ListingState, shipped_view
from orchestra.canon.errors import StoreError, StoreLockError
from orchestra.canon.project import Project
from orchestra.composer import idea as idea_commands
from orchestra.composer.architecture import Scope
from orchestra.conductor.agents.telemetry import (
    TelemetryError,
    TelemetryInputError,
    TranscriptNotFound,
    phase_deliver_dir,
)
from orchestra.conductor.tasks.task_detail import EXECUTION_REPORT_TYPE
from orchestra.conductor.verification.requirements import is_verified
from orchestra.score.facts.detail_facts import PHASE_TYPE
from orchestra.score.planning.blueprint import current_blueprint_record
from orchestra.score.planning.phase import Phase, current_phase_model
from orchestra.score.planning.work_item import WORK_ITEM_TYPE
from orchestra.tools.errors import OrchestraError, ToolError
from orchestra.tuner.evidence.evidence_facts import CHECK_RUN_TYPE
from orchestra.views.read import artifacts
from orchestra.views.read.deliver import (
    EventGroup,
    RunnerPoolsView,
    deliver_fingerprint,
    phase_deliver_view,
    runner_pools,
)
from orchestra.views.read.live import (
    check_output,
    live_runs,
    phase_conversation,
    phase_story,
)
from orchestra.views.read.phase import PhaseRow
from orchestra.views.read.pull_requests import PullRequestListing, listing_version
from orchestra.views.read.records import list_records, records_by_effort
from orchestra.views.read.runs import runs_view
from orchestra.views.read.snapshot import (
    EffortView,
    Snapshot,
    load_snapshot,
    load_work_snapshot,
)
from orchestra.views.read.stages import refs_fingerprint
from orchestra.views.read.task import load_task_detail

if TYPE_CHECKING:
    from dashboard.backend.review import GitHubReview

CachedResponse = (
    schemas.AreasResponse
    | schemas.IdeasResponse
    | schemas.IdeaDetail
    | schemas.RepairsResponse
    | schemas.RepairDetail
    | schemas.ProductResponse
    | schemas.PhaseResponse
    | schemas.TaskResponse
    | schemas.RecordResponse
    | schemas.RunsResponse
)
T = TypeVar("T", bound=CachedResponse)


def pull_requests_off() -> ListingState:
    return "off"


def no_pull_requests() -> PullRequestListing:
    return ()


def api_token(
    store_token: str, refs: str, pull_request_version: str, deliver: str = "", sync_error: str = ""
) -> str:
    sync = f"sync-{hashlib.sha256(sync_error.encode()).hexdigest()[:12]}" if sync_error else ""
    return ".".join(filter(None, (store_token, refs, pull_request_version, deliver, sync)))


def deliver_version(project_root: Path) -> str:
    try:
        fingerprint = deliver_fingerprint(project_root)
    except ToolError as error:
        if error.returncode != 128 or "not a git repository" not in error.stderr:
            raise store.ModelError(f"deliver read failed: {error}") from error
        return ""
    lines = fingerprint.splitlines()
    if all(line.endswith(":missing") for line in lines):
        return ""
    return hashlib.sha256("\n".join(lines).encode()).hexdigest()[:12]


def event_group(group: EventGroup) -> schemas.EventGroup:
    return schemas.EventGroup(
        group=group.group,
        step=group.step,
        events=[schemas.DeliverEvent.model_validate(event) for event in group.events],
        counts=[schemas.EventCount(kind=kind, count=count) for kind, count in group.counts],
        cost_usd=group.cost_usd,
        tokens_total=group.tokens_total,
    )


def runners_response(pools: RunnerPoolsView) -> schemas.RunnersResponse:
    return schemas.RunnersResponse.model_validate(pools)


def phase_summary(phase: PhaseRow) -> schemas.PhaseSummary:
    evidence = phase.evidence
    verified = None
    requirements = None
    stage = ""
    release_ready = False
    if evidence is not None:
        requirements = len(evidence.requirements)
        verified = sum(is_verified(row.status) for row in evidence.requirements)
        stage = evidence.stage
        release_ready = evidence.release_ready
    return schemas.PhaseSummary(
        subject=phase.subject,
        title=phase.title,
        ordinal=phase.ordinal,
        state=phase.state,
        done=phase.done,
        total=phase.total,
        id=phase.id,
        awaiting_signoff=phase.awaiting_signoff,
        sitting=phase.sitting,
        elapsed_minutes=phase.elapsed_minutes,
        unset_estimates=phase.unset_estimates,
        suite=phase.suite,
        milestone=phase.milestone,
        milestone_title=phase.milestone_title,
        stage=stage,
        verified=verified,
        requirements=requirements,
        release_ready=release_ready,
        in_progress=list(phase.in_progress),
        pull_request=schemas.PullRequest.model_validate(phase.progress.pull_request)
        if phase.progress and phase.progress.pull_request
        else None,
    )


def effort_summary(view: EffortView) -> schemas.EffortSummary:
    return schemas.EffortSummary(
        effort=view.effort,
        goal=view.goal,
        kind=view.kind,
        area=view.area,
        finished=view.finished,
        dormant=view.dormant,
        release_ready=view.release_ready,
        phases=[phase_summary(phase) for phase in view.phases],
        milestones=[schemas.MilestoneRow.model_validate(row) for row in view.milestones],
        tasks=[schemas.TaskRow.model_validate(row) for row in view.tasks],
        needs_you=[schemas.NeedsYouItem.model_validate(item) for item in view.needs_you],
        backlog=[schemas.BacklogSummary.model_validate(item) for item in view.backlog],
        origin_ideas=[schemas.IdeaOrigin.model_validate(item) for item in view.origin_ideas],
    )


class StoreSync:
    def __init__(self, target: Project) -> None:
        self.target = target
        self.lock = threading.Lock()
        self.local = False
        self.next_attempt = float("-inf")
        self.error = ""

    def refresh(self) -> None:
        if not self.lock.acquire(blocking=False):
            return
        try:
            now = monotonic()
            if self.local or now < self.next_attempt:
                return
            self.next_attempt = now + 5.0
            try:
                with contextlib.suppress(StoreLockError):
                    self.local = not self.target.sync(wait_limit=1.5)
                    self.error = ""
            except StoreError as error:
                self.error = str(error)
                print(f"dashboard: store sync failed: {self.error}", file=sys.stderr)
        finally:
            self.lock.release()


class Cache:
    """Snapshot and detail cache keyed by the store change token and the pull request listing."""

    def __init__(
        self,
        target: Project,
        read_pull_requests: Callable[[], PullRequestListing] = no_pull_requests,
    ) -> None:
        self.target = replace(target, read_only=True)
        self.store_sync = StoreSync(target)
        self.reviews: PhaseReviewCache[GitHubReview] = PhaseReviewCache()
        self.read_pull_requests = read_pull_requests
        self.pull_requests: PullRequestListing = ()
        self.pull_request_version = ""
        self.lock = threading.Lock()
        self.pull_request_fetch_lock = threading.Lock()
        self.snapshot_build_lock = threading.Lock()
        self.work_build_lock = threading.Lock()
        self.refs = ""
        self.generation = 0
        self.token = ""
        self.deliver = ""
        self.snapshot: Snapshot | None = None
        self.work_snapshot: Snapshot | None = None
        self.details: dict[tuple[str, ...], CachedResponse] = {}

    def sync_refs(self) -> None:
        self.token_only()
        records = store.catalog_records(self.target)
        refs = refs_fingerprint(self.target, records)
        fingerprint = hashlib.sha256(refs.encode()).hexdigest() if refs else ""
        with self.lock:
            if fingerprint != self.refs:
                self.refs = fingerprint
                self._invalidate()

    def sync_pull_requests(self) -> PullRequestListing:
        if not self.pull_request_fetch_lock.acquire(blocking=False):
            with self.lock:
                return self.pull_requests
        try:
            pull_requests = self.read_pull_requests()
            version = listing_version(pull_requests)
            with self.lock:
                if version != self.pull_request_version:
                    self._invalidate()
                self.pull_requests = pull_requests
                self.pull_request_version = version
                return pull_requests
        finally:
            self.pull_request_fetch_lock.release()

    def refresh_pull_requests_soon(self) -> None:
        if not self.pull_request_fetch_lock.locked():
            threading.Thread(target=self.sync_pull_requests, daemon=True).start()

    def watch_token(self, refresh: bool) -> str:
        if refresh:
            self.store_sync.refresh()
            self.sync_refs()
            self.sync_pull_requests()
        review_version = self.reviews.version(refresh)
        with self.lock:
            token = api_token(
                self._sync_store_token(),
                self.refs,
                self.pull_request_version,
                self.deliver,
                self.store_sync.error,
            )
        return ".".join(filter(None, (token, review_version)))

    def _invalidate(self) -> None:
        self.generation += 1
        self.snapshot = None
        self.work_snapshot = None
        self.details.clear()

    def current(self) -> Snapshot:
        snapshot, _ = self._current_with_refs()
        return snapshot

    def _current_with_refs(self) -> tuple[Snapshot, str]:
        self.sync_refs()
        self.refresh_pull_requests_soon()
        with self.snapshot_build_lock:
            token = self.token_only()
            with self.lock:
                if self.snapshot is not None and token == self.token:
                    return self.snapshot, self.refs
                refs = self.refs
                generation = self.generation
                pull_requests = self.pull_requests
            snapshot = load_snapshot(self.target, token=token, pull_requests=pull_requests)
            with self.lock:
                if self.generation == generation and self.token == token:
                    self.snapshot = snapshot
            return snapshot, refs

    def work_current(self, now: datetime) -> Snapshot:
        self.sync_refs()
        self.refresh_pull_requests_soon()
        with self.work_build_lock:
            token = self.token_only()
            with self.lock:
                if self.work_snapshot is not None and token == self.token:
                    return self.work_snapshot
                generation = self.generation
                pull_requests = self.pull_requests
            snapshot = load_work_snapshot(
                self.target, now=now, token=token, pull_requests=pull_requests
            )
            with self.lock:
                if self.generation == generation and self.token == token:
                    self.work_snapshot = snapshot
            return snapshot

    @contextlib.contextmanager
    def request(self) -> Generator[None, None, None]:
        """Pin one change token and one catalog for every read made inside the block."""
        if store.pinned_catalog() is not None:
            yield
            return
        token = self.token_only()
        with store.pinned(store.load_catalog(self.target, token)):
            yield

    def token_only(self) -> str:
        with self.lock:
            return self._sync_store_token()

    def _sync_store_token(self) -> str:
        token = store.current_token(self.target)
        deliver = deliver_version(self.target.project_root)
        if token != self.token or deliver != self.deliver:
            self._invalidate()
            self.token = token
            self.deliver = deliver
        return token

    def drop(self) -> None:
        """Clear snapshot and detail cache after a successful write."""
        with self.lock:
            self._invalidate()
            self.token = ""

    def snapshot_payload(self) -> schemas.SnapshotResponse:
        snapshot, refs = self._current_with_refs()
        sync_error = self.store_sync.error
        token = api_token(
            snapshot.token, refs, listing_version(snapshot.pull_requests), self.deliver, sync_error
        )
        return schemas.SnapshotResponse(
            token=".".join(filter(None, (token, self.reviews.version(False)))),
            generated_at=snapshot.generated_at.isoformat(),
            store=str(self.target.store_path),
            sync_error=sync_error,
            efforts=[effort_summary(view) for view in snapshot.efforts],
        )

    def effort(self, name: str) -> EffortView:
        snapshot = self.current()
        for view in snapshot.efforts:
            if view.effort == name:
                return view
        raise store.ModelNotFoundError(f"effort {name} not found")

    def remember(self, key: tuple[str, ...], load: Callable[[], T], response_type: type[T]) -> T:
        token = self.token_only()
        cache_key = (token, *key)
        with self.lock:
            cached = self.details.get(cache_key)
            generation = self.generation
        if isinstance(cached, response_type):
            return cached
        value = load()
        with self.lock:
            if self.token == token and self.generation == generation:
                self.details[cache_key] = value
        return value


@contextlib.contextmanager
def _telemetry_errors() -> Generator[None, None, None]:
    try:
        yield
    except TranscriptNotFound as exc:
        raise WriteError(str(exc), 404) from exc
    except TelemetryInputError as exc:
        raise WriteError(str(exc), 400) from exc
    except TelemetryError as exc:
        raise WriteError(str(exc), 500) from exc


class Reader:
    """Read accessors and writes behind the FastAPI routes."""

    def __init__(
        self,
        target: Project,
        read_pull_requests: Callable[[], PullRequestListing] = no_pull_requests,
        pull_request_state: Callable[[], ListingState] = pull_requests_off,
    ) -> None:
        self.target = target
        self.cache = Cache(target, read_pull_requests)
        self.pull_request_state = pull_request_state
        self.read_target = self.cache.target

    def token(self) -> schemas.TokenResponse:
        return schemas.TokenResponse(token=self.cache.watch_token(refresh=True))

    def deliver(self, effort: str, phase: str) -> schemas.DeliverResponse:
        with self.cache.request():
            self._require_deliver_phase(effort, phase)
            tasks = records_by_effort(list_records(self.read_target, WORK_ITEM_TYPE))
            reports = list_records(self.read_target, EXECUTION_REPORT_TYPE)
        try:
            view = phase_deliver_view(
                self.target.project_root, phase, tasks=tasks.get(effort, []), reports=reports
            )
        except TelemetryInputError as exc:
            raise WriteError(str(exc), 400) from exc
        except TelemetryError as exc:
            raise WriteError(str(exc), 500) from exc
        return schemas.DeliverResponse(
            phase=view.phase,
            run=None if view.run is None else schemas.RunState.model_validate(view.run),
            event_groups=[event_group(group) for group in view.event_groups],
            task_attempts=[schemas.TaskAttempt.model_validate(item) for item in view.task_attempts],
            totals=schemas.DeliverTotals.model_validate(view.totals),
        )

    def live(self) -> schemas.LiveResponse:
        with _telemetry_errors():
            runs = live_runs(self.target.project_root)
        return schemas.LiveResponse(runs=[schemas.LiveRun.model_validate(run) for run in runs])

    def story(self, phase: str) -> schemas.StoryResponse:
        with _telemetry_errors():
            story = phase_story(
                self.target.project_root,
                phase,
                lambda: list_records(self.read_target, CHECK_RUN_TYPE),
            )
        return schemas.StoryResponse.model_validate(story)

    def conversation(self, phase: str, file: str, offset: int) -> schemas.ConversationResponse:
        with _telemetry_errors():
            part = phase_conversation(self.target.project_root, phase, file, offset)
        return schemas.ConversationResponse.model_validate(part)

    def check_output(self, phase: str, run: str, name: str) -> schemas.CheckOutputResponse:
        with _telemetry_errors():
            output = check_output(self.target.project_root, phase, run, name)
        return schemas.CheckOutputResponse.model_validate(output)

    def runs(self) -> schemas.RunsResponse:
        with self.cache.request():
            pull_requests = self.cache.sync_pull_requests()
            return self.cache.remember(
                ("runs", listing_version(pull_requests)),
                lambda: schemas.RunsResponse.model_validate(
                    runs_view(self.read_target, datetime.now(UTC), pull_requests)
                ),
                schemas.RunsResponse,
            )

    def shipped(self) -> schemas.ShippedResponse:
        with self.cache.request():
            state = self.pull_request_state()
            self.cache.sync_pull_requests()
            snapshot = self.cache.current()
            return schemas.ShippedResponse.model_validate(
                shipped_view(snapshot.efforts, snapshot.pull_requests, state)
            )

    def runners(self) -> schemas.RunnersResponse:
        try:
            return runners_response(runner_pools(self.target.project_root))
        except TelemetryError as exc:
            raise WriteError(str(exc), 500) from exc

    def _require_deliver_phase(self, effort: str, phase: str) -> None:
        try:
            phase_deliver_dir(self.target.project_root, phase)
        except TelemetryInputError as exc:
            raise WriteError(str(exc), 400) from exc
        self.cache.effort(effort)
        phases = records_by_effort(list_records(self.read_target, PHASE_TYPE)).get(effort, [])
        if current_phase_model(phase, phases) is None:
            raise store.ModelNotFoundError(f"phase {phase} not found in {effort}")

    def require_phase(self, effort: str, phase: str) -> Phase:
        try:
            phase_deliver_dir(self.target.project_root, phase)
        except TelemetryInputError as exc:
            raise WriteError(str(exc), 400) from exc
        records = store.catalog_records(self.read_target)
        model = current_phase_model(phase, records)
        if model is None or model.effort != effort:
            raise store.ModelNotFoundError(f"phase {phase} not found in {effort}")
        return model

    def _require_review_phase(self, effort: str, phase: str) -> Phase:
        model = self.require_phase(effort, phase)
        if current_blueprint_record(store.catalog_records(self.read_target), phase) is None:
            raise store.ModelNotFoundError(f"blueprint phase {phase} not found in {effort}")
        return model

    def phase_review(self, effort: str, phase: str) -> schemas.PhaseReviewResponse:
        from dashboard.backend.review import phase_review

        with self.cache.request():
            model = self._require_review_phase(effort, phase)
            try:
                return phase_review(
                    self.read_target,
                    model,
                    store.catalog_records(self.read_target),
                    self.cache.reviews,
                )
            except (OSError, ValueError, ToolError) as exc:
                raise WriteError(str(exc), 500) from exc

    def phase_media(self, effort: str, phase: str, revision: str, file: str) -> tuple[Path, str]:
        from dashboard.backend.review import media_file

        with self.cache.request():
            self._require_review_phase(effort, phase)
            try:
                served = media_file(
                    phase_deliver_dir(self.target.project_root, phase), revision, file
                )
            except (OSError, ValueError) as exc:
                raise WriteError(str(exc), 500) from exc
        if served is None:
            raise WriteError("review media file not found", 404)
        return served

    def snapshot(self) -> schemas.SnapshotResponse:
        with self.cache.request():
            return self.cache.snapshot_payload()

    def areas(self) -> schemas.AreasResponse:
        with self.cache.request():
            return self.cache.remember(
                ("areas",),
                lambda: schemas.AreasResponse(
                    [
                        schemas.AreaView.model_validate(view)
                        for view in areas.load_areas(self.read_target)
                    ]
                ),
                schemas.AreasResponse,
            )

    def repairs(self) -> schemas.RepairsResponse:
        with self.cache.request():
            self.cache.sync_refs()
            return self.cache.remember(
                ("repairs",),
                lambda: schemas.RepairsResponse(groups=repairs.load_repairs(self.read_target)),
                schemas.RepairsResponse,
            )

    def repair(self, slug: str) -> schemas.RepairDetail:
        with self.cache.request():
            self.cache.sync_refs()
            return self.cache.remember(
                ("repair", slug),
                lambda: repairs.load_repair(self.read_target, slug),
                schemas.RepairDetail,
            )

    def sign_off_repair(self, slug: str, head: str, signer: str) -> schemas.OkResponse:
        try:
            repairs.sign_off_repair(self.target, slug, head, signer)
        except ValueError as exc:
            raise WriteError(str(exc), 409) from exc
        self.cache.drop()
        return schemas.OkResponse(ok=True)

    def ideas(self) -> schemas.IdeasResponse:
        with self.cache.request():
            return self.cache.remember(
                ("ideas",),
                lambda: schemas.IdeasResponse.model_validate(ideas.load_ideas(self.read_target)),
                schemas.IdeasResponse,
            )

    def idea(self, reference: str) -> schemas.IdeaDetail:
        with self.cache.request():
            return self.cache.remember(
                ("idea", reference),
                lambda: schemas.IdeaDetail.model_validate(
                    ideas.load_idea(self.read_target, reference)
                ),
                schemas.IdeaDetail,
            )

    def dismiss_idea(
        self, reference: str, reason: str, replaced_by: str | None
    ) -> schemas.OkResponse:
        with self.cache.request():
            subject = ideas.idea_subject(self.read_target, reference)
        try:
            idea_commands.dismiss(self.target, subject, reason, replaced_by)
        except idea_commands.IdeaError as exc:
            raise WriteError(str(exc), 400) from exc
        self.cache.drop()
        return schemas.OkResponse(ok=True)

    def create_idea(
        self,
        title: str,
        area: str | None,
        problem: str | None,
        success: str | None,
        question: str | None,
    ) -> schemas.IdeaDetail:
        cleaned = title.strip()
        if not cleaned:
            raise WriteError("title is empty", 400)
        try:
            record = idea_commands.open_idea(
                self.target,
                cleaned,
                area=area or None,
                problem=problem,
                success=success,
                question=question,
            )
        except idea_commands.IdeaError as exc:
            raise WriteError(str(exc), 400) from exc
        self.cache.drop()
        return self.idea(record["subject"])

    def edit_idea(
        self,
        reference: str,
        title: str,
        area: str,
        problem: str,
        success: str,
        question: str,
        revision: str,
    ) -> schemas.IdeaDetail:
        with self.cache.request():
            subject = ideas.idea_subject(self.read_target, reference)
        try:
            idea_commands.edit_idea(
                self.target,
                subject,
                title=title,
                area=area,
                problem=problem,
                success=success,
                question=question,
                expected_revision=revision,
            )
        except idea_commands.IdeaConflict as exc:
            raise WriteError(str(exc), 409) from exc
        except idea_commands.IdeaError as exc:
            raise WriteError(str(exc), 400) from exc
        self.cache.drop()
        return self.idea(subject)

    def product(self) -> schemas.ProductResponse:
        with self.cache.request():
            return self.cache.remember(
                ("product",),
                lambda: schemas.ProductResponse.model_validate(
                    product.load_product(self.read_target), from_attributes=True
                ),
                schemas.ProductResponse,
            )

    def architecture(self, scope: Scope | None, revision: str) -> schemas.ArchitectureResponse:
        with self.cache.request():
            return schemas.ArchitectureResponse.model_validate(
                architecture.load_architecture(self.read_target, scope, revision)
            )

    def hub(self) -> schemas.HubResponse:
        now = datetime.now(UTC)
        with self.cache.request():
            snapshot = self.cache.work_current(now)
        view = hub.build_hub(snapshot, now)
        return schemas.HubResponse.model_validate(view).model_copy(
            update={"sync_error": self.cache.store_sync.error}
        )

    def phase(self, effort: str, phase: str) -> schemas.PhaseResponse:
        def load() -> schemas.PhaseResponse:
            detail = load_phase_detail(self.read_target, effort, phase, pull_requests)
            return schemas.PhaseResponse(
                detail=schemas.PhaseDetail.model_validate(detail),
                progress=schemas.Progress.model_validate(detail.progress)
                if detail.progress
                else None,
            )

        with self.cache.request():
            self.cache.sync_refs()
            pull_requests = self.cache.sync_pull_requests()
            key = ("phase", effort, phase, listing_version(pull_requests))
            return self.cache.remember(key, load, schemas.PhaseResponse)

    def task(self, task_id: str) -> schemas.TaskResponse:
        with self.cache.request():
            return self.cache.remember(
                ("task", task_id),
                lambda: schemas.TaskResponse(
                    detail=schemas.TaskDetail.model_validate(
                        load_task_detail(self.read_target, task_id)
                    )
                ),
                schemas.TaskResponse,
            )

    def record(self, record_id: str) -> schemas.RecordResponse:
        with self.cache.request():
            return self.cache.remember(
                ("record", record_id),
                lambda: schemas.RecordResponse(
                    record=schemas.StoredRecord.model_validate(
                        records.load_record(self.read_target, record_id)
                    )
                ),
                schemas.RecordResponse,
            )

    def artifact(self, effort: str, phase: str, path: str) -> ServedArtifact:
        target = self.read_target
        with store.pinned(store.load_catalog(target, store.current_token(target))):
            return load_artifact(target, effort, phase, path, self.cache.sync_pull_requests)

    def artifact_library(self) -> schemas.ArtifactLibraryResponse:
        with self.cache.request():
            return schemas.ArtifactLibraryResponse.model_validate(
                artifacts.library(self.read_target)
            )

    def artifact_history(self, subject: str) -> schemas.ArtifactHistoryResponse:
        with self.cache.request():
            return schemas.ArtifactHistoryResponse.model_validate(
                artifacts.history(self.read_target, subject)
            )

    def artifact_content(self, revision: str) -> ServedArtifact:
        with self.cache.request():
            return load_artifact_revision(self.read_target, revision)

    def artifact_compare(self, base: str, head: str) -> schemas.ArtifactCompareResponse:
        with self.cache.request():
            return schemas.ArtifactCompareResponse.model_validate(
                artifacts.compare(self.read_target, base, head)
            )


class WriteError(OrchestraError):
    """HTTP-mapped failure for a dashboard write."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
