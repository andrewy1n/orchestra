from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

from dashboard.backend.server import schemas
from dashboard.backend.server.service import WriteError
from dashboard.dev.seeds import (
    BP_DONE,
    BP_DRAFT,
    BP_MERGED,
    DRAFT_DIFF,
    GH_SCRIPT,
    PLAIN_DIFF,
    PR_URL,
    REVIEW_CHECKS,
    REVIEW_DEFAULTS,
    REVIEW_HEAD,
    REVIEW_MERGED,
    REVIEW_OPENED,
    REVIEW_PUSHED,
    REVIEW_SCREENS,
    REVIEW_STATE,
    REVIEW_TOUR_SCENARIOS,
    REVIEW_WIDTHS,
    SHIPPED_CHANGES,
    UI_DIFF,
)
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject, Record
from orchestra.score.planning.phase import Phase


def review_checks(state: str) -> list[JsonObject]:
    rows: list[JsonObject] = []
    for index, (name, seconds) in enumerate(sorted(REVIEW_CHECKS, key=lambda row: row[1])):
        started = REVIEW_PUSHED
        done = state in ("ready", "noui", "single-demo", "tour", "merged", "unchecked") or (
            state in ("running", "auto") and index < 15
        )
        running = state in ("running", "auto") and 15 <= index < 19
        if done:
            end = started + timedelta(seconds=seconds)
            rows.append(
                {
                    "name": name,
                    "source": "ci",
                    "state": "pass",
                    "url": f"{PR_URL}242/checks/{name}",
                    "duration_seconds": seconds,
                    "started_at": started.isoformat(),
                    "completed_at": end.isoformat(),
                }
            )
        else:
            rows.append(
                {
                    "name": name,
                    "source": "ci",
                    "state": "pending" if running else "missing",
                    "url": "",
                    "duration_seconds": seconds // 2 if running else None,
                    "started_at": started.isoformat() if running else None,
                    "completed_at": None,
                }
            )
    return rows


def review_demos(head: str, *, single: bool) -> schemas.ReviewDemoManifest:
    scenarios = [
        schemas.ReviewDemoScenario(
            id="deleted-source",
            title="Deleted source lookup",
            short="Deleted source",
            trigger="GET /api/sources/deleted",
            summary_before="500 Internal Server Error",
            summary_after="404 Not Found",
            changed=True,
            kind="http",
            before='HTTP/1.1 500 Internal Server Error\n{"error":"missing file"}',
            after='HTTP/1.1 404 Not Found\n{"error":"source not found"}',
        ),
        schemas.ReviewDemoScenario(
            id="updater-report",
            title="Updater report",
            short="Updater report",
            trigger="Open the updater report after a refresh.",
            summary_before="Token missing",
            summary_after="Refresh complete",
            changed=True,
            kind="html",
            before="<p>Token missing</p>",
            after="<p>Refresh complete</p>",
        ),
    ]
    return schemas.ReviewDemoManifest(
        revision=head,
        base="b" * 40,
        digest=f"seed-{single}",
        probe="sources",
        scenarios=scenarios[:1] if single else scenarios,
    )


def review_tour(head: str) -> schemas.ReviewTourManifest:
    scenarios = [
        schemas.ReviewTourScenario(
            id=identifier,
            sentence=sentence,
            new=False,
            result="passed",
            error=None,
            screenshot=None,
            clip=f"{identifier}.webm",
            before_error=None,
            images=[
                schemas.ReviewTourImage(
                    name=image_name,
                    width=int(width),
                    before=f"{identifier}-{image_name}-{width}-before.png",
                    after=f"{identifier}-{image_name}-{width}.png",
                )
                for width in REVIEW_WIDTHS
            ],
        )
        for identifier, sentence, image_name in REVIEW_TOUR_SCENARIOS
    ]
    return schemas.ReviewTourManifest(
        revision=head,
        base="b" * 40,
        digest="e2e-tour",
        script="tour.ts",
        scenarios=scenarios,
    )


def review_response(
    state: str, number: int = 242, *, ui: bool = True
) -> schemas.PhaseReviewResponse:
    head = REVIEW_HEAD
    tour_unavailable = state == "tour-unavailable"
    if tour_unavailable:
        state = "ready"
    draft = state == "draft"
    merged = state == "merged"
    running = state in ("running", "auto")
    blocked = state == "blocked"
    unchecked = state == "unchecked"
    plain = state in ("noui", "single-demo")
    diff = DRAFT_DIFF if draft else PLAIN_DIFF if plain else UI_DIFF
    findings: list[JsonObject] = []
    if blocked:
        findings.append(
            {
                "task": "review-page",
                "kind": "focus",
                "severity": "major",
                "expected": "Every control shows a focus ring.",
                "observed": "The close button of the idea panel shows no focus ring.",
                "blocking": True,
                "locations": ["dashboard/frontend/src/lib/screens/ConfirmModal.svelte:31"],
            }
        )
    if not (draft or plain):
        findings.append(
            {
                "task": "review-page",
                "kind": "layout",
                "severity": "minor",
                "expected": "The page keeps its height.",
                "observed": "The effort page is 267 px taller on a phone than before.",
                "blocking": False,
                "locations": ["dashboard/frontend/src/lib/screens/shared.css:14"],
            }
        )
    reasons: list[JsonObject]
    if merged:
        reasons = [{"kind": "pull-request-closed", "detail": "pull request is no longer open"}]
    elif draft:
        reasons = [{"kind": "draft", "detail": "pull request is a Draft"}]
    elif blocked:
        reasons = [{"kind": "human-findings", "detail": "1 problem to fix"}]
    elif unchecked:
        reasons = [
            {
                "kind": "phase-gate",
                "detail": f"base commit {'b' * 40} is not in the local repository",
            }
        ]
    elif running:
        reasons = [{"kind": "ci-pending", "detail": "4 checks are running"}]
    else:
        reasons = [{"kind": "human-policy", "detail": "land.merge is human"}]
    has_media = ui and not (draft or plain)
    media: JsonObject | None = None
    if has_media:
        media = {
            "revision": head,
            "video": "walkthrough.webm",
            "files": [],
            "chapters": [
                {"screen": name, "start": start} for name, start, _state in REVIEW_SCREENS
            ],
            "screens": [
                {
                    "name": name,
                    "state": kind,
                    "images": {
                        width: {
                            "before": f"{name}-{width}-before.webp" if kind == "changed" else None,
                            "after": f"{name}-{width}-after.webp",
                        }
                        for width in REVIEW_WIDTHS
                    },
                }
                for name, _start, kind in REVIEW_SCREENS
            ],
        }
    action: str | None = None
    if state in ("ready", "noui", "single-demo", "tour", "running", "refused"):
        action = "merge"
    elif state == "auto":
        action = "cancel"
    tour = review_tour(head) if state == "tour" else None
    body: dict[str, object] = {
        "github_state": "available",
        "pull_request": {
            "number": number,
            "title": "fix: test deleted sources and give the dashboard updater its token"
            if plain
            else "feat(dashboard): give every page the shared Work style",
            "url": f"{PR_URL}{number}",
            "state": "MERGED" if merged else "OPEN",
            "is_draft": draft,
            "head_sha": head,
            "created_at": REVIEW_OPENED.isoformat(),
            "updated_at": REVIEW_PUSHED.isoformat(),
            "merged_at": REVIEW_MERGED.isoformat() if merged else None,
            "closed_at": REVIEW_MERGED.isoformat() if merged else None,
            "merge_commit": "d0a90cd" + "0" * 33 if merged else None,
        },
        "diff": [
            {"group": group, "files": files, "additions": added, "deletions": removed}
            for group, files, added, removed in diff
        ],
        "checks": [] if draft else review_checks(state),
        "review_state": "no-review" if draft else "available",
        "review": None
        if draft
        else {
            "verdict": "NEEDS_WORK" if blocked else "PASS",
            "head": head,
            "findings": findings,
        },
        "media_state": "available" if media else "no-ui-change",
        "media": media,
        "merge_decision": {
            "head": head,
            "decision": "wait-for-human"
            if state in ("ready", "noui", "single-demo", "tour", "auto", "refused")
            else "blocked",
            "reasons": reasons,
            "pending_ci": running,
            "mergeability_checked": state
            in (
                "ready",
                "noui",
                "single-demo",
                "tour",
                "running",
                "auto",
                "refused",
                "blocked",
            ),
        },
        "request_state": "requested" if state == "auto" else "none",
        "requested_head": head if state == "auto" else None,
        "merge_action": action,
        "tour_state": "unavailable"
        if tour_unavailable
        else "available"
        if tour is not None
        else "no-tour",
        "tour": None if tour is None else tour.model_dump(mode="json"),
    }
    if plain:
        body.update(
            demo_state="available",
            demos=review_demos(head, single=state == "single-demo"),
            attention=[
                {
                    "tag": "Notice",
                    "tone": "warn",
                    "summary": "Updater token required",
                    "details": ["The dashboard updater reads the token on startup."],
                },
            ],
            change_map=[
                {
                    "name": "Source lookup",
                    "summary": "Handles deleted sources.",
                    "files": ["dashboard/backend/sources.py"],
                },
            ],
            audit=schemas.ReviewAudit(
                passed=21,
                total=21,
                head=head,
                base="b" * 40,
                review_verdict="PASS",
                receipts=[
                    schemas.ReviewAuditReceipt(
                        name="Deleted source lookup",
                        dimension="Block",
                        status="pass",
                        record_id="check-sources",
                    )
                ],
            ),
        )
    return schemas.PhaseReviewResponse.model_validate(body)


def no_pull_request() -> schemas.PhaseReviewResponse:
    return schemas.PhaseReviewResponse(
        github_state="no-pull-request",
        review_state="no-review",
        media_state="no-ui-change",
        request_state="none",
    )


def fake_phase_review(
    _project: Project, phase: Phase, _records: list[Record], _cache: object
) -> schemas.PhaseReviewResponse:
    state = REVIEW_STATE.get(phase.subject)
    if state is not None:
        return review_response(state)
    if phase.subject in REVIEW_DEFAULTS:
        default, number = REVIEW_DEFAULTS[phase.subject]
        return review_response(default, number, ui=False)
    return no_pull_request()


def fake_start_merge(
    _project: Project, body: schemas.PhaseMergeRequest
) -> schemas.PhaseMergeResponse:
    state = REVIEW_STATE.get(body.phase)
    if state == "refused":
        raise WriteError(
            f"stale head {body.head}; pull request head is {'f' * 40} and worktree head is {'f' * 40}",
            409,
        )
    moves = {
        ("ready", "merge"): "merged",
        ("running", "merge"): "auto",
        ("auto", "cancel"): "running",
    }
    if state is None or (state, body.action) not in moves or body.head != REVIEW_HEAD:
        raise WriteError("no request is possible in this state", 409)
    REVIEW_STATE[body.phase] = moves[(state, body.action)]
    return schemas.PhaseMergeResponse(ok=True)


def pull_request_row(
    number: int,
    branch: str,
    *,
    title: str = "",
    merged_at: datetime | None = None,
    draft: bool = False,
    size: tuple[int, int] = (120, 14),
) -> dict[str, object]:
    return {
        "number": number,
        "state": "MERGED" if merged_at else "OPEN",
        "isDraft": draft,
        "mergedAt": merged_at.strftime("%Y-%m-%dT%H:%M:%SZ") if merged_at else None,
        "url": f"{PR_URL}{number}",
        "headRefName": branch,
        "headRefOid": "abc",
        "isCrossRepository": False,
        "title": title or f"Merge {branch}",
        "additions": size[0],
        "deletions": size[1],
    }


def write_fake_gh(bin_dir: Path, now: datetime) -> None:
    bin_dir.mkdir(parents=True, exist_ok=True)
    script = bin_dir / "gh"
    script.write_text(GH_SCRIPT, encoding="utf-8")
    script.chmod(0o755)
    rows = [
        pull_request_row(11, f"phase/{BP_DONE}", merged_at=now - timedelta(hours=50)),
        pull_request_row(12, f"phase/{BP_DRAFT}", draft=True),
        pull_request_row(14, f"phase/{BP_MERGED}", merged_at=now - timedelta(hours=24.9)),
        *(
            pull_request_row(
                20 + index,
                f"change-{index}",
                title=title,
                merged_at=now - timedelta(hours=hours),
                size=size,
            )
            for index, (title, hours, size) in enumerate(SHIPPED_CHANGES)
        ),
    ]
    (bin_dir / "pull-requests.json").write_text(json.dumps(rows), encoding="utf-8")
