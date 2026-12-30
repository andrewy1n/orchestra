"""Prepare a response and record the results of its comment repair round."""

from __future__ import annotations

import json
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from orchestra.canon.sections import body_section
from orchestra.canon.types import JsonObject, JsonValue
from orchestra.canon.workspace import Workspace
from orchestra.conductor.landing.external_comments import (
    external_comment_marker,
    external_comment_reason,
    render_external_comments,
    repair_commit_for,
    replace_external_comments,
    safe_comment_text,
)
from orchestra.conductor.landing.landing import Landing, latest_pull_request
from orchestra.conductor.landing.repair_round import RepairFailure
from orchestra.conductor.landing.review_comments import (
    REPLY_MARKER,
    ReviewComment,
    ReviewCommentClient,
    posted_replies,
    read_comments,
    select_comments,
)
from orchestra.conductor.verification.repair_pass import RepairPass, phase_repair_passes
from orchestra.config.project_config import load_project_config_at_revision
from orchestra.score.lookups import corrected_ids
from orchestra.stage.deliver import triage, verify_loop
from orchestra.stage.deliver.context import JobFailed, Run
from orchestra.stage.deliver.finish import Delivered, finish
from orchestra.stage.deliver.preflight import Refused
from orchestra.stage.deliver.routing import can_serve
from orchestra.tools.git import Git
from orchestra.tuner.evidence.evidence_facts import FINDING_TYPE
from orchestra.tuner.evidence.records import Finding, read_finding

_FOLLOW_UP = {
    "fix": "Repair the comment.",
    "decline": "Reply with the reason.",
    "escalate": "Ask for a human decision.",
}


@dataclass(frozen=True)
class Response:
    landing: Landing
    draft: bool
    comments: tuple[ReviewComment, ...]
    reviewers: tuple[str, ...]
    selected: tuple[ReviewComment, ...]
    posted: dict[str, str]
    findings: tuple[Finding, ...]


@dataclass(frozen=True)
class RepairedResponse:
    pending: tuple[Finding, ...]
    scope: verify_loop.ResponseScope
    blocker: str | None


def comment_findings(run: Run) -> tuple[Finding, ...]:
    records = run.project.records()
    corrected = corrected_ids(records, snapshot=False)
    return tuple(
        finding
        for record in records
        if record["record_type"] == FINDING_TYPE
        and record["id"] not in corrected
        and record["subject"].startswith("comment:")
        and (finding := read_finding(record)).phase == run.phase
    )


def _failure_name(finding: Finding) -> str:
    return f"finding:{finding.record['subject']}"


def _response_pass_index(passes: Sequence[RepairPass], findings: Sequence[Finding]) -> int:
    names = {_failure_name(finding) for finding in findings if not finding.resolution_note}
    return next(
        (
            index
            for index, done in enumerate(passes)
            if names.intersection(done.failure_fingerprints)
        ),
        len(passes),
    )


def _sync_branch(run: Run, remote_head: str, pending_base: str | None) -> None:
    git = Git(run.ready.place.worktree)
    head = git.head()
    if head == remote_head:
        return
    if git.resolve(remote_head) is None:
        git.text("fetch", "--no-tags", "origin", remote_head)
    if git.is_ancestor(head, remote_head) and not pending_base:
        git.text("merge", "--ff-only", remote_head)
        return
    if git.is_ancestor(remote_head, head):
        return
    raise Refused("the phase branch does not hold the pull request head and cannot fast-forward")


def prepare_response(
    run: Run,
    client: ReviewCommentClient,
    *,
    only: Collection[int] = (),
    skip: Collection[int] = (),
) -> Response:
    """Check response preconditions after deliver preflight, without writing records."""
    if any(item.lifecycle_state != "done" for item in run.items()):
        raise Refused(f"finish the work items with `deliver run {run.phase}` first")
    for role in ("triage", "repair", "review", "outcome"):
        if not can_serve(run.ready.agents, run.role_route(role), run.router.flags):
            raise Refused(f"runner check failed: no runner can serve {role}")
    landing = latest_pull_request(run.project.records(), run.phase)
    if landing is None or not landing.number:
        raise Refused(f"phase {run.phase!r} has no landing with a pull request")
    state, remote_head = client.pull_request_state(landing.number)
    if state != "OPEN":
        raise Refused(f"pull request #{landing.number} is not open")
    place = run.ready.place
    reviewers = load_project_config_at_revision(place.repo, place.base).review.external.reviewers
    if not reviewers:
        raise Refused("review.external.reviewers is empty at the Landing base")
    pending_base = verify_loop.pending_repair_base(run)
    if Git(place.worktree).status_porcelain() and pending_base is None:
        raise Refused("the phase worktree has uncommitted changes")
    comments = read_comments(client, landing.number)
    readable = select_comments(comments, reviewers)
    logins = {login.casefold() for login in reviewers}
    reviewer_ids = {
        comment.id
        for comment in comments
        if comment.login is not None and comment.login.casefold() in logins
    }
    if unknown := sorted(set(only) - reviewer_ids):
        raise Refused("--only does not name a reviewer comment: " + ", ".join(map(str, unknown)))
    selected = tuple(
        comment
        for comment in readable
        if (not only or comment.id in only) and comment.id not in skip
    )
    findings = comment_findings(run)
    draft = client.pull_request_is_draft(landing.number)
    posted = posted_replies(comments, reviewers, client.account_login())
    _sync_branch(run, remote_head, pending_base)
    return Response(landing, draft, comments, reviewers, selected, posted, findings)


def _evidence(decision: triage.Classified, readable: Sequence[ReviewComment]) -> str:
    comment = decision.comment

    def entry(item: ReviewComment, size: int) -> JsonObject:
        return {"id": item.id, "body": item.body[:size]}

    thread = sorted(
        (
            item
            for item in readable
            if item.thread_key == comment.thread_key and item.id != comment.id
        ),
        key=lambda item: item.id,
    )

    def block(size: int) -> str:
        context: list[JsonValue] = [entry(item, size) for item in thread]
        data: JsonObject = {
            **entry(comment, size),
            "class": decision.comment_class,
            "url": comment.url,
            "thread_key": list(comment.thread_key),
            "thread": context,
            "prefix": triage.prefix_class(comment.body),
        }
        return f"```json\n{json.dumps(data)}\n```"

    limit = verify_loop.OUTPUT_LIMIT
    while len(block(0)) > limit:
        thread.pop()
    low, high = 0, min(limit, max(len(item.body) for item in (comment, *thread)))
    while low < high:
        middle = (low + high + 1) // 2
        if len(block(middle)) <= limit:
            low = middle
        else:
            high = middle - 1
    return block(low)


def _section(finding: Finding, name: str) -> str:
    return body_section(finding.record.get("body") or "", name)


def finding_data(finding: Finding) -> JsonValue:
    evidence = _section(finding, "Evidence")
    data: JsonValue = json.loads(evidence.removeprefix("```json\n").removesuffix("\n```"))
    return data


def _body(evidence: str, reason: str, follow_up: str) -> str:
    cleaned = " ".join(reason.split())
    return (
        f"## Evidence\n\n{evidence}\n\n"
        f"## Consequence\n\nReason: {cleaned}\n\n## Follow-up\n\n{follow_up}\n"
    )


def _create(run: Run, decision: triage.Classified, readable: Sequence[ReviewComment]) -> Finding:
    comment = decision.comment
    return read_finding(
        run.project.create(
            record_type=FINDING_TYPE,
            subject=comment.fingerprint,
            payload={
                "phase": run.phase,
                "effort": run.ready.phase.effort,
                "claim": f"External review comment {comment.id}",
                "basis": comment.url,
                "invalidated_when": "The external review comment is edited or withdrawn.",
                "needs": "none",
            },
            body=_body(
                _evidence(decision, readable), decision.reason, _FOLLOW_UP[decision.comment_class]
            ),
        )
    )


def _transition(run: Run, finding: Finding, state: str, reason: str = "") -> Finding:
    body = _body(_section(finding, "Evidence"), reason, _FOLLOW_UP["escalate"]) if reason else None
    return read_finding(
        run.project.update(
            finding.id,
            record_type=FINDING_TYPE,
            transition=state,
            payload={"needs": "human" if state == "disputed" else "none"},
            body=body,
            expected_revision=finding.record["revision"],
        )
    )


def _reconcile(run: Run, findings: dict[str, Finding], passes: Sequence[RepairPass]) -> None:
    by_name = {name: done for done in passes for name in done.failure_fingerprints}
    for fingerprint, finding in findings.items():
        if finding.record["lifecycle_state"] != "asserted":
            continue
        action = _section(finding, "Follow-up")
        if action == _FOLLOW_UP["decline"]:
            findings[fingerprint] = _transition(run, finding, "refuted")
        elif action == _FOLLOW_UP["escalate"]:
            findings[fingerprint] = _transition(run, finding, "disputed")
        elif (done := by_name.get(_failure_name(finding))) is not None:
            if done.outcome == "repaired" and _failure_name(finding) in done.addressed:
                findings[fingerprint] = _transition(run, finding, "supported")
            else:
                findings[fingerprint] = _transition(run, finding, "disputed", done.summary)


def _retract(run: Run, findings: dict[str, Finding], selected: Sequence[ReviewComment]) -> None:
    overrides = [
        comment
        for comment in selected
        if comment.fingerprint in findings
        and not findings[comment.fingerprint].resolution_note
        and triage.prefix_class(comment.body)
    ]
    for fingerprint, finding in findings.items():
        if finding.record["lifecycle_state"] != "disputed":
            continue
        data = finding_data(finding)
        if isinstance(data, dict) and any(
            override.fingerprint != fingerprint
            and list(override.thread_key) == data.get("thread_key")
            and override.id >= int(fingerprint.split(":")[1])
            for override in overrides
        ):
            findings[fingerprint] = _transition(run, finding, "retracted")


def repair_response(run: Run, response: Response) -> RepairedResponse:
    """Classify the selection and finish its repair round, returning publication inputs."""
    findings = {finding.record["subject"]: finding for finding in response.findings}
    handled = {
        fingerprint for fingerprint, finding in findings.items() if finding.resolution_note
    } | response.posted.keys()
    decisions = triage.classify(
        run,
        [
            comment
            for comment in response.selected
            if comment.fingerprint not in findings and comment.fingerprint not in handled
        ],
        comments=response.comments,
        reviewers=response.reviewers,
        handled=handled,
    )

    has_pending = bool(decisions) or any(not item.resolution_note for item in findings.values())
    pending_base = verify_loop.pending_repair_base(run) if has_pending else None
    resume_blocker = verify_loop.resume_repair(run) if has_pending else None
    passes = phase_repair_passes(run.project.records(), run.phase)
    if (
        pending_base
        and passes
        and all(name.startswith("finding:comment:") for name in passes[-1].failure_fingerprints)
    ):
        resume_blocker = None
    readable = select_comments(response.comments, response.reviewers)
    for decision in decisions:
        findings[decision.comment.fingerprint] = _create(run, decision, readable)
    _reconcile(run, findings, passes)
    _retract(run, findings, response.selected)

    fixes = [
        finding for finding in findings.values() if finding.record["lifecycle_state"] == "asserted"
    ]
    earlier = _response_pass_index(passes, list(findings.values()))
    if fixes:
        reason = verify_loop.contradiction(run)
        if reason is None:
            failures = [
                RepairFailure(_failure_name(finding), "finding", finding.claim) for finding in fixes
            ]
            reason = verify_loop.repair(
                run, verify_loop.ResponseScope(earlier, ()), failures=failures
            )
            passes = phase_repair_passes(run.project.records(), run.phase)
            _reconcile(run, findings, passes)
        if reason:
            for finding in fixes:
                fingerprint = finding.record["subject"]
                if findings[fingerprint].record["lifecycle_state"] == "asserted":
                    findings[fingerprint] = _transition(run, finding, "disputed", reason)

    for fingerprint, reply in response.posted.items():
        finding = findings.get(fingerprint)
        if finding is not None and not finding.resolution_note:
            findings[fingerprint] = _record_reply(run, finding, reply)
    pending = tuple(
        finding for _, finding in sorted(findings.items()) if not finding.resolution_note
    )
    requested = tuple(
        data
        for finding in pending
        if finding.record["lifecycle_state"] == "supported"
        and isinstance(data := finding_data(finding), dict)
        and data.get("class") == "fix"
    )
    escalations = [
        f"{finding.basis}: {safe_comment_text(external_comment_reason(finding))}"
        for _, finding in sorted(findings.items())
        if finding.record["lifecycle_state"] == "disputed"
    ]
    return RepairedResponse(
        pending,
        verify_loop.ResponseScope(earlier, requested),
        "\n".join(escalations) or resume_blocker,
    )


def _record_reply(run: Run, finding: Finding, reply: str) -> Finding:
    return read_finding(
        run.project.update(
            finding.id,
            record_type=FINDING_TYPE,
            payload={"resolution_note": reply},
            expected_revision=finding.record["revision"],
        )
    )


def _prefixed(finding: Finding) -> bool:
    data = finding_data(finding)
    return isinstance(data, dict) and data.get("prefix") in ("fix", "decline")


def _publish(
    run: Run,
    workspace: Workspace,
    client: ReviewCommentClient,
    response: Response,
    repaired: RepairedResponse,
) -> Delivered:
    landing = response.landing
    result = Delivered(landing.url, response.draft)
    live = client.pull_request_body(landing.number)
    at_landing = Git(run.ready.place.worktree).head() == landing.head_sha
    unpublished = tuple(
        finding
        for finding in repaired.pending
        if not at_landing or external_comment_marker(finding) not in live
    )
    if not at_landing or (response.draft and any(map(_prefixed, unpublished))):
        verification_blocker = verify_loop.verify(run, repaired.scope)
        blockers = dict.fromkeys(filter(None, (repaired.blocker, verification_blocker)))
        result = finish(run, workspace, lambda path: client, "\n".join(blockers) or None)
    elif any(finding.record["lifecycle_state"] == "disputed" for finding in unpublished):
        result = finish(run, workspace, lambda path: client, repaired.blocker)

    live = client.pull_request_body(landing.number)
    section = render_external_comments(run.project.records(), run.phase)
    updated = replace_external_comments(live, section)
    if updated != live:
        client.update_pull_request_body(landing.number, updated)
    return result


def _how_to_answer(kind: str) -> str:
    if kind == "line":
        return "Reply in this thread with `/fix` or `/decline`."
    if kind in ("conversation", "review"):
        return (
            "Edit the original comment so it starts with `/fix` or `/decline`. "
            "A new comment does not clear the escalation."
        )
    raise JobFailed("a comment has an invalid recorded thread")


def _reply_text(
    finding: Finding, draft: bool, passes: Sequence[RepairPass], *, kind: str = ""
) -> str:
    state = finding.record["lifecycle_state"]
    reason = safe_comment_text(external_comment_reason(finding))
    if state == "supported":
        commit = repair_commit_for(passes, finding.record["subject"])
        if not commit:
            raise JobFailed(f"{finding.claim} has no recorded repair commit")
        if draft:
            return f"Changed in {commit[:7]}. The pull request is a Draft; see its blockers."
        return f"Fixed in {commit[:7]}."
    if state == "disputed":
        return f"Needs your decision: {reason}\n\n{_how_to_answer(kind)}"
    if state in ("refuted", "retracted"):
        return f"Not changed: {reason}"
    raise JobFailed(f"{finding.claim} is still awaiting repair")


def _reply(
    run: Run,
    client: ReviewCommentClient,
    response: Response,
    repaired: RepairedResponse,
    delivered: Delivered,
) -> None:
    number = response.landing.number
    passes = phase_repair_passes(run.project.records(), run.phase)
    account = client.account_login()
    for finding in repaired.pending:
        fingerprint = finding.record["subject"]
        posted = posted_replies(read_comments(client, number), response.reviewers, account)
        if fingerprint in posted:
            _record_reply(run, finding, posted[fingerprint])
            continue
        data = finding_data(finding)
        thread = data.get("thread_key") if isinstance(data, dict) else None
        if not isinstance(thread, list) or len(thread) != 2:
            raise JobFailed(f"{finding.claim} has no recorded thread")
        kind, root = thread
        if not isinstance(kind, str):
            raise JobFailed(f"{finding.claim} has an invalid recorded thread")
        marker = f"{REPLY_MARKER} finding={fingerprint} -->"
        reply = f"{marker}\n{_reply_text(finding, delivered.draft, passes, kind=kind)}"
        if kind == "line" and isinstance(root, int) and not isinstance(root, bool):
            client.reply_to_review_comment(number, root, reply)
        elif kind in ("conversation", "review"):
            reply += f"\n\n[Original comment]({finding.basis})"
            client.post_conversation_comment(number, reply)
        else:
            raise JobFailed(f"{finding.claim} has an invalid recorded thread")
        _record_reply(run, finding, reply)


def publish_response(
    run: Run, workspace: Workspace, client: ReviewCommentClient, response: Response
) -> Delivered:
    repaired = repair_response(run, response)
    if not repaired.pending:
        return Delivered(response.landing.url, response.draft)
    delivered = _publish(run, workspace, client, response, repaired)
    _reply(run, client, response, repaired, delivered)
    return delivered
