"""Read the evidence shown on a phase's Review tab."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Literal

from dashboard.backend.server import schemas
from dashboard.backend.server.pull_requests import PhaseReviewCache, ReviewRead
from orchestra.canon.check_run import read_check_run as recorded_check
from orchestra.canon.project import Project
from orchestra.canon.sections import body_section
from orchestra.canon.types import JsonObject, JsonValue, Record
from orchestra.conductor.agents.telemetry import phase_deliver_dir, read_run_state
from orchestra.conductor.landing import gate, land
from orchestra.conductor.landing.demo_media import DemoManifest, read_demo_media
from orchestra.conductor.landing.landing import (
    Landing,
    latest_landing,
    latest_pull_request,
    phase_place,
)
from orchestra.conductor.landing.merge_decision import MergeDecision, MergeReason, decide_merge
from orchestra.conductor.landing.merge_evidence import (
    EvidenceError,
    EvidenceSnapshot,
    collect_evidence,
    post_merge_blockers,
)
from orchestra.conductor.landing.merge_request import read_merge_request
from orchestra.conductor.landing.proof_summary import ProofSummary, proof_summary
from orchestra.conductor.landing.tour_media import TourManifest, read_tour_media
from orchestra.conductor.landing.visual_report import find_visual_report
from orchestra.conductor.verification.evidence.head_evidence import EvidenceIndex, latest_review
from orchestra.conductor.verification.repair_pass import phase_repair_passes
from orchestra.conductor.verification.review.reviewer import parse_recorded_review
from orchestra.config.project_config import load_project_config, load_project_config_at_revision
from orchestra.score.planning.phase import Phase
from orchestra.tools import Git, ToolError
from orchestra.tools.github import PULL_REQUEST_DETAIL_FIELDS, GitHubGh, GitHubPullRequestDetails
from orchestra.tools.github_urls import pull_request_coordinates
from orchestra.tuner.catalog import paths_in_scope

_MEDIA_TYPES = {".webp": "image/webp", ".png": "image/png", ".webm": "video/webm"}
_REVISION = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})")


@dataclass(frozen=True)
class DiffFile:
    path: str
    additions: int
    deletions: int


@dataclass(frozen=True)
class GitHubReview:
    details: GitHubPullRequestDetails
    pull: schemas.ReviewPullRequest
    body: str
    files: tuple[DiffFile, ...]
    evidence: EvidenceSnapshot

    @property
    def ci_pending(self) -> bool:
        states = {item.check: item.state for item in self.evidence.results}
        return self.details.state == "OPEN" and any(
            states.get(check, "missing") in ("missing", "pending")
            for check in self.evidence.required_checks
        )


def _object(value: JsonValue) -> JsonObject:
    if not isinstance(value, dict):
        raise ValueError("GitHub returned an invalid pull request field")
    return value


def _rows(value: JsonValue) -> tuple[JsonObject, ...]:
    if not isinstance(value, list):
        raise ValueError("GitHub returned an invalid pull request list")
    return tuple(map(_object, value))


def _diff_file(file: JsonObject, field: str) -> DiffFile:
    path, additions, deletions = file.get(field), file.get("additions"), file.get("deletions")
    if not isinstance(path, str) or not PurePosixPath(path).parts:
        raise ValueError("GitHub returned an invalid diff path")
    if type(additions) is not int or type(deletions) is not int:
        raise ValueError("GitHub returned invalid diff counts")
    return DiffFile(path, additions, deletions)


class _ReviewGitHub(GitHubGh):
    def review(self, landing: Landing) -> GitHubReview:
        host, owner, repo, _ = pull_request_coordinates(landing.url)
        fields = (
            f"{PULL_REQUEST_DETAIL_FIELDS},title,body,createdAt,updatedAt,closedAt,"
            "mergeCommit,files,changedFiles"
        )
        data = _object(
            self._json(
                "pr", "view", str(landing.number), "--json", fields, "-R", f"{host}/{owner}/{repo}"
            )
        )
        details = self.parse_pull_request_details(landing.number, data)
        files = tuple(_diff_file(file, "path") for file in _rows(data.get("files")))
        if len(files) != data.get("changedFiles"):
            pages = self._json(
                "api",
                "--hostname",
                host,
                "--paginate",
                "--slurp",
                f"repos/{owner}/{repo}/pulls/{landing.number}/files?per_page=100",
            )
            if not isinstance(pages, list):
                raise ValueError("GitHub returned an invalid pull request diff")
            files = tuple(_diff_file(file, "filename") for page in pages for file in _rows(page))
            if len(files) != data.get("changedFiles"):
                raise ValueError("GitHub returned an incomplete pull request diff")
            latest = self._json(
                "pr",
                "view",
                str(landing.number),
                "--json",
                PULL_REQUEST_DETAIL_FIELDS,
                "-R",
                f"{host}/{owner}/{repo}",
            )
            if self.parse_pull_request_details(landing.number, latest) != details:
                raise ValueError("GitHub pull request changed while reading the diff")
        body = data.get("body")
        if not isinstance(body, str):
            raise ValueError("GitHub returned an invalid pull request description")
        commit = data.get("mergeCommit")
        pull = schemas.ReviewPullRequest.model_validate(
            {
                "number": details.number,
                "url": details.url,
                "state": details.state,
                "is_draft": details.is_draft,
                "head_sha": details.head_sha,
                "title": data.get("title"),
                "created_at": data.get("createdAt"),
                "updated_at": data.get("updatedAt"),
                "merged_at": data.get("mergedAt"),
                "closed_at": data.get("closedAt"),
                "merge_commit": _object(commit).get("oid") if commit is not None else None,
            }
        )
        config = load_project_config(self.root)
        if config.merge_evidence_adapter is None:
            evidence = EvidenceSnapshot(
                details.head_sha, unresolved="merge_evidence.adapter must be configured"
            )
        else:
            evidence = collect_evidence(self.root, details.url, config, include_closed=True)
            if evidence.head != details.head_sha:
                raise EvidenceError(
                    evidence.unresolved or "GitHub pull request head changed during refresh"
                )
        return GitHubReview(details, pull, body, files, evidence)


def _group(path: str) -> schemas.DiffGroupName:
    parts = PurePosixPath(path).parts
    suffix = PurePosixPath(path).suffix
    if set(parts) & {"tests", "test", "__tests__", "e2e"} or re.search(
        r"(^test_|[.](test|spec)[.])", parts[-1]
    ):
        return "tests"
    if "docs" in parts or suffix in {".md", ".rst", ".adoc"}:
        return "docs"
    if suffix in {".css", ".scss", ".sass", ".less"}:
        return "styles"
    if suffix in {".svelte", ".vue", ".tsx", ".jsx"}:
        return "components"
    if suffix in {".py", ".js", ".ts", ".rs", ".sh", ".go", ".java", ".rb", ".c", ".h", ".cpp"}:
        return "code"
    return "other"


def _diff(files: Sequence[DiffFile]) -> list[schemas.ReviewDiffGroup]:
    groups: dict[schemas.DiffGroupName, schemas.ReviewDiffGroup] = {}
    for file in files:
        group = _group(file.path)
        row = groups.setdefault(group, schemas.ReviewDiffGroup(group=group))
        row.files += 1
        row.additions += file.additions
        row.deletions += file.deletions
    return sorted(groups.values(), key=lambda row: (-(row.additions + row.deletions), row.group))


def _checks(gh: GitHubReview) -> list[schemas.ReviewCheck]:
    observed = {item.check: item for item in gh.evidence.results}
    checks: list[schemas.ReviewCheck] = []
    for check in gh.evidence.required_checks:
        item = observed.get(check)
        url = item.run_url if item is not None else ""
        state = item.state if item is not None else "missing"
        start = item.started_at if item is not None else None
        end = item.completed_at if item is not None else None
        if end is None and state == "pending":
            end = datetime.now(UTC)
        duration = (
            max(0.0, (end - start).total_seconds())
            if start is not None and end is not None
            else None
        )
        checks.append(
            schemas.ReviewCheck(
                name=check.name,
                source=check.source,
                state=state,
                url=url,
                duration_seconds=duration,
                started_at=start,
                completed_at=item.completed_at if item is not None else None,
            )
        )
    return checks


def _media_type(file: str) -> str | None:
    path = Path(file)
    return _MEDIA_TYPES.get(path.suffix) if path.name == file else None


def _media_directory(directory: Path, revision: str) -> Path | None:
    if not _REVISION.fullmatch(revision):
        return None
    visual = directory / "visual"
    head = visual / revision
    if directory.is_symlink() or visual.is_symlink() or head.is_symlink():
        return None
    return head


def read_media(directory: Path, revision: str) -> schemas.ReviewMedia | None:
    head = _media_directory(directory, revision)
    if head is None:
        return None
    manifest = head / "manifest.json"
    if manifest.is_symlink() or not manifest.is_file():
        return None
    data = schemas.ReviewMedia.model_validate_json(manifest.read_bytes())
    named = set(data.files)
    referenced: set[str] = set()
    if data.video is not None:
        referenced.add(data.video)
    for screen in data.screens:
        for pair in screen.images.values():
            referenced.add(pair.after)
            if pair.before is not None:
                referenced.add(pair.before)
    if data.revision != revision or not referenced <= named or not all(map(_media_type, named)):
        raise ValueError("invalid visual media manifest")
    return data


def _tour_manifest_files(manifest: schemas.ReviewTourManifest) -> set[str]:
    names: set[str] = set()
    for scenario in manifest.scenarios:
        names.add(scenario.clip)
        if scenario.screenshot is not None:
            names.add(scenario.screenshot)
        for image in scenario.images:
            names.add(image.after)
            if image.before is not None:
                names.add(image.before)
    return names


def media_file(directory: Path, revision: str, file: str) -> tuple[Path, str] | None:
    media_type = _media_type(file)
    head = _media_directory(directory, revision)
    if media_type is None or head is None:
        return None
    media = read_media(directory, revision)
    if media is not None and file in media.files:
        path = head / file
        if path.is_file() and not path.is_symlink():
            return path, media_type
    tour_state, tour = _tour_fields(directory, revision)
    if tour_state == "available" and tour is not None and file in _tour_manifest_files(tour):
        path = directory / "tour" / revision / file
        if path.is_file() and not path.is_symlink():
            return path, media_type
    return None


def _review(records: list[Record], phase: Phase) -> tuple[schemas.ReviewVerdict | None, bool]:
    record = latest_review(EvidenceIndex(records), phase.subject, phase.effort)
    if record is None:
        return None, False
    parsed = parse_recorded_review(record.get("body") or "")
    verdict = parsed["verdict"]
    if verdict not in ("PASS", "NEEDS_WORK"):
        return None, True
    return schemas.ReviewVerdict(
        verdict=verdict,
        head=recorded_check(record).revision,
        findings=[schemas.ReviewFinding.model_validate(finding) for finding in parsed["findings"]],
    ), True


def _decision(
    project: Project,
    phase: Phase,
    records: list[Record],
    landing: Landing,
    gh: GitHubReview,
    changed: tuple[str, ...],
) -> MergeDecision:
    root = project.project_root
    head = landing.head_sha or ""
    place = phase_place(phase, root)
    if gh.details.state != "OPEN":
        return MergeDecision(
            head,
            "blocked",
            (MergeReason("pull-request-closed", "pull request is no longer open"),),
            False,
        )
    if not place.worktree.is_dir():
        return MergeDecision(
            head,
            "blocked",
            (MergeReason("phase-gate", f"phase worktree {place.worktree} is missing"),),
            False,
        )
    git = Git(place.worktree)
    local = git.head()
    terms = [
        *gate.gate_terms(project, phase.subject, head_worktree=place.worktree),
        *gate.merge_sign_off_terms(project, phase.subject, head),
    ]
    latest = latest_landing(records, phase.subject)
    run = read_run_state(root, phase.subject)
    if latest is None or not latest.published:
        terms.append(gate.Term("landing", False, "the landing is not Ready"))
    if run is not None and run.status == "blocked":
        terms.append(gate.Term("deliver", False, run.blocker or "the deliver run is blocked"))
    if local != head or git.status_porcelain():
        terms.append(
            gate.Term("worktree", False, "the worktree is dirty or differs from the published head")
        )
    config = load_project_config_at_revision(place.worktree, local)
    base = gh.details.base_sha
    fork = git.try_merge_base(local, base) if git.resolve(base) is not None else None
    if fork is None:
        return MergeDecision(
            head,
            "blocked",
            (
                MergeReason(
                    "phase-gate",
                    f"base commit {base} is not in the local repository",
                ),
            ),
            False,
        )
    base_config = load_project_config_at_revision(place.worktree, base)
    deviations = land.detect_contract_deviations(
        place.worktree,
        records,
        phase.subject,
        phase_repair_passes(records, phase.subject),
        body_section(gh.body, "Contract Deviations").splitlines(),
        project=project,
    )
    return decide_merge(
        head=head,
        terms=terms,
        snapshot=gh.evidence,
        pull_request=gh.details,
        changed_paths=changed,
        open_human_findings=post_merge_blockers(records),
        config=config,
        base_config=base_config,
        base_changed_paths=git.changed_paths(fork, base),
        contract_deviations=deviations,
        visual_report_head=head if find_visual_report(project, phase.subject, head) else None,
    )


def _demo_fields(
    directory: Path, head: str | None
) -> tuple[Literal["no-demo", "available", "unavailable"], schemas.ReviewDemoManifest | None]:
    if head is None:
        return "no-demo", None
    try:
        manifest = read_demo_media(directory, head)
    except (ValueError, OSError):
        return "unavailable", None
    if manifest is None:
        return "no-demo", None
    return "available", _demo_manifest(manifest)


def _demo_manifest(manifest: DemoManifest) -> schemas.ReviewDemoManifest:
    return schemas.ReviewDemoManifest(
        revision=manifest.revision,
        base=manifest.base,
        digest=manifest.digest,
        probe=manifest.probe,
        scenarios=[
            schemas.ReviewDemoScenario(
                id=scenario.id,
                title=scenario.title,
                short=scenario.short,
                trigger=scenario.trigger,
                summary_before=scenario.summary_before,
                summary_after=scenario.summary_after,
                changed=scenario.changed,
                kind=scenario.kind,
                before=scenario.before,
                after=scenario.after,
                files=list(scenario.files),
            )
            for scenario in manifest.scenarios
        ],
    )


def _tour_fields(
    directory: Path, head: str | None
) -> tuple[Literal["no-tour", "available", "unavailable"], schemas.ReviewTourManifest | None]:
    if head is None:
        return "no-tour", None
    try:
        manifest = read_tour_media(directory, head)
    except (ValueError, OSError):
        return "unavailable", None
    if manifest is None:
        return "no-tour", None
    return "available", _tour_manifest(manifest)


def _tour_manifest(manifest: TourManifest) -> schemas.ReviewTourManifest:
    return schemas.ReviewTourManifest(
        revision=manifest.revision,
        base=manifest.base,
        digest=manifest.digest,
        script=manifest.script,
        scenarios=[
            schemas.ReviewTourScenario(
                id=scenario.id,
                sentence=scenario.sentence,
                new=scenario.new,
                result=scenario.result,
                error=scenario.error,
                screenshot=scenario.screenshot,
                clip=scenario.clip,
                images=[
                    schemas.ReviewTourImage(
                        name=image.name,
                        width=image.width,
                        before=image.before,
                        after=image.after,
                    )
                    for image in scenario.images
                ],
                before_error=scenario.before_error,
            )
            for scenario in manifest.scenarios
        ],
    )


def _place_worktree(phase: Phase, root: Path) -> tuple[Path | None, str]:
    try:
        place = phase_place(phase, root)
    except (ValueError, OSError, ToolError):
        return None, "main"
    worktree = place.worktree if place.worktree.is_dir() else None
    return worktree, place.base


def _proof_fields(
    project: Project,
    phase: Phase,
    records: list[Record],
    *,
    head: str | None,
    gh: GitHubReview | None,
) -> tuple[
    list[schemas.ReviewAttentionItem],
    list[schemas.ReviewChangeArea],
    schemas.ReviewAudit | None,
]:
    worktree, place_base = _place_worktree(phase, project.project_root)
    merged = gh is not None and gh.details.state != "OPEN"
    if merged:
        worktree = None
    changed = tuple(file.path for file in gh.files) if gh is not None else None
    base = gh.details.base_sha if gh is not None else place_base
    try:
        summary = proof_summary(
            records,
            phase,
            worktree=worktree,
            head=head or "",
            base=base,
            changed_paths=changed,
            store=project.project_root,
        )
    except (ValueError, OSError, ToolError) as error:
        message = f"Proof summary unavailable: {error}"
        notice = schemas.ReviewAttentionItem(
            tag="Notice", tone="warn", summary=message, details=[message]
        )
        return [notice], [], None
    return _attention(summary), _change_map(summary), _audit(summary)


def _attention(summary: ProofSummary) -> list[schemas.ReviewAttentionItem]:
    return [
        schemas.ReviewAttentionItem(
            tag=item.tag, tone=item.tone, summary=item.summary, details=list(item.details)
        )
        for item in summary.attention
    ]


def _change_map(summary: ProofSummary) -> list[schemas.ReviewChangeArea]:
    return [
        schemas.ReviewChangeArea(name=area.name, summary=area.summary, files=list(area.files))
        for area in summary.change_map
    ]


def _audit(summary: ProofSummary) -> schemas.ReviewAudit:
    audit = summary.audit
    return schemas.ReviewAudit(
        passed=audit.passed,
        total=audit.total,
        head=audit.head,
        base=audit.base,
        review_verdict=audit.review_verdict,
        receipts=[
            schemas.ReviewAuditReceipt(
                name=receipt.name,
                dimension=receipt.dimension,
                status=receipt.status,
                record_id=receipt.record_id,
            )
            for receipt in audit.receipts
        ],
    )


def phase_review(
    project: Project,
    phase: Phase,
    records: list[Record],
    cache: PhaseReviewCache[GitHubReview],
) -> schemas.PhaseReviewResponse:
    root = project.project_root
    landing = latest_pull_request(records, phase.subject)
    read = (
        cache.current(landing.url, lambda: _ReviewGitHub(root).review(landing))
        if landing is not None
        else ReviewRead[GitHubReview]()
    )
    gh = read.value
    review, reviewed = _review(records, phase)
    directory = phase_deliver_dir(root, phase.subject)
    requested = read_merge_request(directory)
    head = (
        gh.details.head_sha
        if gh is not None
        else landing.head_sha
        if landing is not None
        else review.head
        if review is not None
        else None
    )
    if head is None:
        worktree, _base = _place_worktree(phase, root)
        if worktree is not None:
            try:
                head = Git(worktree).head()
            except (OSError, ToolError, ValueError):
                head = None
    media = read_media(directory, head) if head is not None else None
    demo_state, demos = _demo_fields(directory, head)
    tour_state, tour = _tour_fields(directory, head)
    attention, change_map, audit = _proof_fields(project, phase, records, head=head, gh=gh)
    response = schemas.PhaseReviewResponse(
        github_state="no-pull-request",
        review=review,
        review_state="available"
        if review is not None
        else "unavailable"
        if reviewed
        else "no-review",
        media=media,
        media_state="available" if media is not None else "no-ui-change",
        requested_head=requested,
        request_state="none" if requested is None else "unknown",
        attention=attention,
        change_map=change_map,
        audit=audit,
        demo_state=demo_state,
        demos=demos,
        tour_state=tour_state,
        tour=tour,
    )
    if landing is None:
        return response
    if gh is None:
        response.github_state = "unavailable" if read.error is not None else "loading"
        response.github_error = read.error
        if media is None:
            response.media_state = "unavailable"
        return response

    response.github_state = "available"
    response.pull_request = gh.pull
    response.diff = _diff(gh.files)
    response.checks = _checks(gh)
    changed = tuple(file.path for file in gh.files)
    if media is None:
        config = load_project_config(root)
        visual = config.review.visual
        if visual is not None and paths_in_scope(config.checks[visual.check].scope, changed):
            response.media_state = "unavailable"
    if requested is not None:
        response.request_state = "requested" if requested == head else "stale"
    decision = _decision(project, phase, records, landing, gh, changed)
    response.merge_decision = schemas.ReviewMergeDecision.model_validate(decision)
    if gh.details.state == "OPEN":
        if requested is not None and requested == head == landing.head_sha:
            response.merge_action = "cancel"
        elif decision.decision == "wait-for-human" or decision.pending_ci:
            response.merge_action = "merge"
    return response
