"""Read and write surface for the web dashboard FastAPI app."""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable, Generator
from dataclasses import replace
from datetime import datetime, timezone
from typing import TypeVar

import orchestra.views.read.journal as journal
import orchestra.views.read.store as store
from dashboard.backend import (
    approval,
    architecture,
    areas,
    backlog,
    dismiss,
    hub,
    ideas,
    product,
)
from dashboard.backend.phase import (
    load_decision_log,
    load_phase_detail,
    load_requirement_detail,
    tabs_for,
)
from dashboard.backend.server import schemas
from orchestra.canon.project import Project
from orchestra.composer.architecture import Scope
from orchestra.conductor.verification.requirements import is_verified
from orchestra.views.read.phase import PhaseRow
from orchestra.views.read.snapshot import (
    BacklogItem,
    EffortView,
    NeedsYouItem,
    Snapshot,
    landing_facts,
    load_snapshot,
    load_work_snapshot,
    with_landing,
)
from orchestra.views.read.stages import refs_fingerprint
from orchestra.views.read.task import load_task_detail

CachedResponse = (
    schemas.AreasResponse
    | schemas.IdeasResponse
    | schemas.ProductResponse
    | schemas.PhaseResponse
    | schemas.TaskResponse
    | schemas.JournalResponse
    | schemas.RecordResponse
    | schemas.RequirementResponse
)
T = TypeVar("T", bound=CachedResponse)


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
    )


def effort_summary(view: EffortView) -> schemas.EffortSummary:
    return schemas.EffortSummary(
        effort=view.effort,
        goal=view.goal,
        position=view.position,
        kind=view.kind,
        area=view.area,
        finished=view.finished,
        dormant=view.dormant,
        release_ready=view.release_ready,
        phases=[phase_summary(phase) for phase in view.phases],
        milestones=[schemas.MilestoneRow.model_validate(row) for row in view.milestones],
        tasks=[schemas.TaskRow.model_validate(row) for row in view.tasks],
        needs_you=[schemas.NeedsYouSummary.model_validate(item) for item in view.needs_you],
        backlog=[schemas.BacklogSummary.model_validate(item) for item in view.backlog],
        origin_ideas=[schemas.IdeaOrigin.model_validate(item) for item in view.origin_ideas],
    )


def needs_payload(item: NeedsYouItem) -> schemas.NeedsYouItem:
    choices = [
        schemas.ConfirmChoice.model_validate(choice) for choice in approval.confirm_choices(item)
    ]
    return schemas.NeedsYouItem.model_validate(
        {**vars(item), "approval": schemas.Approval(confirm_choices=choices)}
    )


class Cache:
    """Snapshot and detail cache keyed by ``orchestra.views.read.store.change_token``."""

    def __init__(self, target: Project) -> None:
        self.target = replace(target, read_only=True)
        self.lock = threading.Lock()
        self.snapshot_build_lock = threading.Lock()
        self.work_build_lock = threading.Lock()
        self.refs = ""
        self.generation = 0
        self.token = ""
        self.snapshot: Snapshot | None = None
        self.work_snapshot: Snapshot | None = None
        self.details: dict[tuple[str, ...], CachedResponse] = {}

    def sync_refs(self) -> None:
        self.token_only()
        records = store.catalog_records(self.target)
        refs = refs_fingerprint(self.target, records)
        with self.lock:
            if refs != self.refs:
                self.refs = refs
                self.generation += 1
                self.snapshot = None
                self.work_snapshot = None
                self.details.clear()

    def current(self) -> Snapshot:
        self.sync_refs()
        with self.snapshot_build_lock:
            token = self.token_only()
            with self.lock:
                if self.snapshot is not None and token == self.token:
                    return self.snapshot
                generation = self.generation
            snapshot = load_snapshot(self.target, token=token)
            facts = {
                phase: fact
                for view in snapshot.efforts
                for phase, fact in landing_facts(view, self.target.project_root).items()
            }
            if facts:
                snapshot = with_landing(self.target, snapshot, facts)
            with self.lock:
                if self.generation == generation and self.token == token:
                    self.snapshot = snapshot
            return snapshot

    def work_current(self, now: datetime) -> Snapshot:
        self.sync_refs()
        with self.work_build_lock:
            token = self.token_only()
            with self.lock:
                if self.work_snapshot is not None and token == self.token:
                    return self.work_snapshot
                generation = self.generation
            snapshot = load_work_snapshot(self.target, now=now, token=token)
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
            token = store.current_token(self.target)
            if token != self.token:
                self.generation += 1
                self.snapshot = None
                self.work_snapshot = None
                self.details.clear()
                self.token = token
            return self.token

    def drop(self) -> None:
        """Clear snapshot and detail cache after a successful write."""
        with self.lock:
            self.generation += 1
            self.snapshot = None
            self.work_snapshot = None
            self.details.clear()
            self.token = ""

    def snapshot_payload(self) -> schemas.SnapshotResponse:
        snapshot = self.current()
        return schemas.SnapshotResponse(
            token=snapshot.token,
            generated_at=snapshot.generated_at.isoformat(),
            store=str(self.target.store_path),
            efforts=[effort_summary(view) for view in snapshot.efforts],
        )

    def effort(self, name: str) -> EffortView:
        snapshot = self.current()
        for view in snapshot.efforts:
            if view.effort == name:
                return view
        raise store.ModelError(f"effort {name} not found")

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


class Reader:
    """Read accessors and writes behind the FastAPI routes."""

    def __init__(self, target: Project) -> None:
        self.target = target
        self.cache = Cache(target)
        self.read_target = self.cache.target

    def token(self) -> schemas.TokenResponse:
        return schemas.TokenResponse(token=self.cache.token_only())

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

    def ideas(self) -> schemas.IdeasResponse:
        with self.cache.request():
            return self.cache.remember(
                ("ideas",),
                lambda: schemas.IdeasResponse.model_validate(
                    ideas.load_open_ideas(self.read_target)
                ),
                schemas.IdeasResponse,
            )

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
        now = datetime.now(timezone.utc)
        with self.cache.request():
            snapshot = self.cache.work_current(now)
        view = hub.build_hub(snapshot, now)
        return schemas.HubResponse.model_validate(view)

    def phase(self, effort: str, phase: str) -> schemas.PhaseResponse:
        def load() -> schemas.PhaseResponse:
            detail = load_phase_detail(self.read_target, effort, phase)
            log = load_decision_log(self.read_target, effort, phase, history=False)
            return schemas.PhaseResponse(
                detail=schemas.PhaseDetail.model_validate(detail),
                progress=schemas.Progress.model_validate(detail.progress)
                if detail.progress
                else None,
                tabs=list(tabs_for(detail)),
                decisions=schemas.DecisionLog.model_validate(log),
            )

        with self.cache.request():
            self.cache.sync_refs()
            return self.cache.remember(("phase", effort, phase), load, schemas.PhaseResponse)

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

    def journal(self, effort: str) -> schemas.JournalResponse:
        def load() -> schemas.JournalResponse:
            opened, rest = journal.ordered(journal.load_journal(self.read_target, effort))
            return schemas.JournalResponse(
                open=[schemas.JournalItem.model_validate(item) for item in opened],
                rest=[schemas.JournalItem.model_validate(item) for item in rest],
            )

        with self.cache.request():
            return self.cache.remember(("journal", effort), load, schemas.JournalResponse)

    def record(self, record_id: str) -> schemas.RecordResponse:
        with self.cache.request():
            return self.cache.remember(
                ("record", record_id),
                lambda: schemas.RecordResponse(
                    record=schemas.StoredRecord.model_validate(
                        journal.load_record(self.read_target, record_id)
                    )
                ),
                schemas.RecordResponse,
            )

    def requirement(self, effort: str, phase: str, requirement: str) -> schemas.RequirementResponse:
        with self.cache.request():
            return self.cache.remember(
                ("requirement", effort, phase, requirement),
                lambda: schemas.RequirementResponse(
                    detail=schemas.RequirementDetail.model_validate(
                        load_requirement_detail(self.read_target, effort, phase, requirement)
                    )
                ),
                schemas.RequirementResponse,
            )

    def needs(self, effort: str, item_id: str) -> schemas.NeedsResponse:
        with self.cache.request():
            view = self.cache.effort(effort)
        for item in view.needs_you:
            if item.id == item_id:
                return schemas.NeedsResponse(item=needs_payload(item))
        raise store.ModelError(f"needs-you item {item_id} not found")

    def backlog(self, effort: str, item_id: str) -> schemas.BacklogResponse:
        with self.cache.request():
            view = self.cache.effort(effort)
        for item in view.backlog:
            if item.id == item_id:
                return schemas.BacklogResponse(item=schemas.BacklogItem.model_validate(item))
        raise store.ModelError(f"backlog item {item_id} not found")

    def _find_needs(self, item_id: str, effort: str | None = None) -> NeedsYouItem:
        if effort:
            view = self.cache.effort(effort)
            for item in view.needs_you:
                if item.id == item_id:
                    return item
            raise store.ModelError(f"needs-you item {item_id} not found")
        for view in self.cache.current().efforts:
            for item in view.needs_you:
                if item.id == item_id:
                    return item
        raise store.ModelError(f"needs-you item {item_id} not found")

    def _find_backlog(self, item_id: str, effort: str | None = None) -> BacklogItem:
        if effort:
            view = self.cache.effort(effort)
            for item in view.backlog:
                if item.id == item_id:
                    return item
            raise store.ModelError(f"backlog item {item_id} not found")
        for view in self.cache.current().efforts:
            for item in view.backlog:
                if item.id == item_id:
                    return item
        raise store.ModelError(f"backlog item {item_id} not found")

    def write_needs(self, body: dict[str, object]) -> schemas.OkResponse:
        """POST /api/needs — clear a human Needs-you item through dismiss."""
        item_id = str(body.get("id") or "").strip()
        action = str(body.get("action") or "").strip().lower()
        if not item_id or not action:
            raise WriteError("missing id or action", 400)
        effort = str(body.get("effort") or "").strip() or None
        note_raw = body.get("note")
        note = None if note_raw is None else str(note_raw).strip() or None
        if approval.note_required_for(action) and not note:
            raise WriteError("note required", 400)
        item = self._find_needs(item_id, effort)
        if not dismiss.is_dismissible(item.kind):
            raise WriteError(f"cannot dismiss {item.kind}", 400)
        revision = body.get("revision")
        if revision is not None:
            item = replace(item, revision=str(revision))
        try:
            # Always the process default; ignore any signer field on the body.
            dismiss.dismiss_item(
                self.target,
                item,
                action=action,
                note=note,
                signer=dismiss.default_signer() if action == "sign" else None,
            )
        except dismiss.DismissRefused as exc:
            raise WriteError(str(exc), 400) from exc
        except dismiss.DismissError as exc:
            message = str(exc)
            if message == dismiss.STALE_MESSAGE or "changed since opened" in message.lower():
                raise WriteError(message, 409) from exc
            raise WriteError(message, 400) from exc
        self.cache.drop()
        return schemas.OkResponse(ok=True)

    def write_backlog(self, body: dict[str, object]) -> schemas.OkResponse:
        """POST /api/backlog — dismiss or promote an open backlog item."""
        item_id = str(body.get("id") or "").strip()
        action = str(body.get("action") or "").strip().lower()
        if not item_id or not action:
            raise WriteError("missing id or action", 400)
        effort = str(body.get("effort") or "").strip() or None
        item = self._find_backlog(item_id, effort)
        try:
            if action == "dismiss":
                backlog.dismiss_item(
                    self.target,
                    item,
                    reason=str(body.get("reason") or "").strip(),
                    replaced_by=str(body.get("replaced_by") or "").strip(),
                )
            elif action == "promote":
                backlog.promote_item(self.target, item)
            else:
                raise WriteError(f"unsupported action {action!r}", 400)
        except backlog.BacklogRefused as exc:
            raise WriteError(str(exc), 400) from exc
        except backlog.BacklogError as exc:
            raise WriteError(str(exc), 400) from exc
        self.cache.drop()
        return schemas.OkResponse(ok=True)


class WriteError(Exception):
    """HTTP-mapped failure for a Needs-you or backlog write."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
