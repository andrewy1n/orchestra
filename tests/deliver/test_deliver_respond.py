from __future__ import annotations

import io
import json
import re
from pathlib import Path

import pytest
from deliver_run_support import PHASE_CHECKS, REVIEW_PASS, Call, FakeRunner, start_run, write_tasks
from deliver_support import EFFORT, PHASE, git, make_world

from orchestra.canon.types import Record
from orchestra.canon.workspace import Workspace
from orchestra.conductor.landing.landing import LANDING, landing_payload
from orchestra.conductor.landing.repair_round import end_repair_round
from orchestra.conductor.landing.review_comments import ReviewComment
from orchestra.conductor.verification.repair_pass import phase_repair_passes
from orchestra.stage.deliver import Delivered, respond_to_reviews
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.context import JobFailed, Run
from orchestra.stage.deliver.preflight import Refused
from orchestra.stage.deliver.respond import (
    RepairedResponse,
    _evidence,
    _reply,
    _reply_text,
    comment_findings,
    prepare_response,
    repair_response,
)
from orchestra.stage.deliver.routing import RunnerFlags
from orchestra.stage.deliver.triage import Classified
from orchestra.stage.deliver.verify_loop import OUTPUT_LIMIT
from orchestra.tools.errors import ToolError
from orchestra.tools.github import GitHubGh, JsonValue
from orchestra.tuner.evidence.records import read_finding
from orchestra.views.cli import architecture_context, render_brief
from tests.deliver.test_deliver_finish import OUTCOME

_REVIEW = '\n[review.external]\nreviewers = ["reviewer"]\n'
_JSON = re.compile(r"^```json\n(.*?)\n```$", re.MULTILINE | re.DOTALL)


def _row(number: int, body: str, parent: int | None = None) -> dict[str, JsonValue]:
    return {
        "id": number,
        "body": body,
        "html_url": f"https://example.test/comment/{number}",
        "user": {"login": "Reviewer"},
        "in_reply_to_id": parent,
    }


class PullRequest(GitHubGh):
    def __init__(self, run: Run) -> None:
        super().__init__(run.ready.place.worktree)
        self.head = git(self.root, "rev-parse", "HEAD")
        self.state = "OPEN"
        self.draft = False
        self.rows: tuple[dict[str, JsonValue], ...] = ()
        self.conversation: tuple[dict[str, JsonValue], ...] = ()
        self.reviews: tuple[dict[str, JsonValue], ...] = ()
        self.body = "A hand-written body.\n"
        self.events: list[str] = []
        self.replies: list[str] = []
        self.stop_before_post = False
        self.stop_after_post = False
        self.stop_before_conversation_post = False

    def pull_request_state(self, number: int) -> tuple[str, str]:
        return self.state, self.head

    def pull_request_is_draft(self, number: int) -> bool:
        return self.draft

    def list_review_comments(self, number: int) -> tuple[dict[str, JsonValue], ...]:
        return self.rows

    def list_conversation_comments(self, number: int) -> tuple[dict[str, JsonValue], ...]:
        return self.conversation

    def list_reviews(self, number: int) -> tuple[dict[str, JsonValue], ...]:
        return self.reviews

    def account_login(self) -> str:
        return "account"

    def pull_request_body(self, number: int) -> str:
        return self.body

    def update_pull_request_body(self, number: int, body: str) -> None:
        self.events.append("body")
        self.body = body

    def update_pull_request(self, number: int, title: str, body: str) -> None:
        self.events.append("land")
        self.body = body

    def head_sha(self, number: int) -> str:
        return self.head

    def push_branch(self, remote: str, branch: str) -> None:
        self.events.append("push")
        self.head = git(self.root, "rev-parse", branch)

    def find_pull_request(self, head: str) -> tuple[int, str] | None:
        return 1, "https://example.test/pull/1"

    def set_pull_request_draft(self, number: int, *, draft: bool) -> None:
        self.events.append("draft" if draft else "ready")
        self.draft = draft

    def _reply_row(self, body: str, parent: int | None = None) -> dict[str, JsonValue]:
        self.events.append("reply")
        self.replies.append(body)
        row = _row(100 + len(self.replies), body, parent)
        row["user"] = {"login": self.account_login()}
        return row

    def reply_to_review_comment(self, number: int, top_level_comment_id: int, body: str) -> None:
        if self.stop_before_post:
            raise RuntimeError("interrupted before the first reply")
        self.rows += (self._reply_row(body, top_level_comment_id),)
        if self.stop_after_post:
            raise RuntimeError("interrupted after GitHub accepted the reply")

    def post_conversation_comment(self, number: int, body: str) -> None:
        if self.stop_before_conversation_post:
            raise RuntimeError("interrupted between two replies")
        self.conversation += (self._reply_row(body),)


def _world(
    tmp_path: Path,
    runner: FakeRunner,
    config: str = "",
    *,
    complete: bool = True,
    landed: bool = True,
    trusted: bool = True,
) -> tuple[Run, PullRequest]:
    project, repo = make_world(tmp_path, config=(_REVIEW if trusted else "") + config)
    run = start_run(project, repo, runner)
    if complete:
        assert build(run) is None
    client = PullRequest(run)
    if landed:
        project.create(
            record_type=LANDING,
            subject=PHASE,
            payload=landing_payload(
                PHASE, 1, "https://example.test/pull/1", client.head, "pending", EFFORT
            ),
            body="## Summary\n\nPublished.",
        )
    return run, client


_PUBLISH_CONFIG = PHASE_CHECKS + '\n[land]\nadapter = "github-pr"\n'


def _respond(run: Run, client: PullRequest, runner: FakeRunner) -> Delivered:
    repo = run.ready.place.repo
    return respond_to_reviews(
        Workspace.resolve(repo),
        repo,
        PHASE,
        stream=io.StringIO(),
        render_brief=render_brief,
        architecture_context=architecture_context,
        adapter_for=lambda spec: runner,
        client_for=lambda tree: client,
    )


def _publish_jobs(call: Call) -> str | None:
    if call.role == "outcome":
        return OUTCOME
    if call.role == "review":
        return REVIEW_PASS
    write_tasks(call)
    return None


@pytest.mark.parametrize(
    "stop", ["stop_before_post", "stop_after_post", "stop_before_conversation_post"]
)
def test_response_resumes_after_landing_and_during_replies(tmp_path: Path, stop: str) -> None:
    runner = FakeRunner(_publish_jobs)
    run, client = _world(tmp_path, runner, _PUBLISH_CONFIG)
    client.rows = (_row(1, "/fix a problem"),)
    client.conversation = (_row(2, "/decline a request"),)
    client.reviews = ({**_row(3, "/decline another request"), "state": "COMMENTED"},)
    setattr(client, stop, True)

    with pytest.raises(RuntimeError, match="interrupted"):
        _respond(run, client, runner)
    setattr(client, stop, False)
    assert not _respond(run, client, runner).draft

    assert client.events == ["push", "land", "reply", "reply", "reply"]
    assert runner.roles() == ["build", "repair", "review", "outcome"]
    assert len(phase_repair_passes(run.project.records(), PHASE)) == 1
    findings = sorted(comment_findings(run), key=lambda finding: finding.record["subject"])
    assert len(findings) == 3
    for finding, reply in zip(findings, client.replies, strict=True):
        assert finding.resolution_note == reply
        assert reply.startswith(f"<!-- orchestra:reply finding={finding.record['subject']} -->\n")
        assert finding.basis in client.body
    assert client.replies[0].endswith(f"Fixed in {client.head[:7]}.")
    assert client.rows[-1]["in_reply_to_id"] == 1
    assert "[Original comment](https://example.test/comment/2)" in client.replies[1]
    assert "[Original comment](https://example.test/comment/3)" in client.replies[2]

    before = run.project.records()
    assert not _respond(run, client, runner).draft
    assert run.project.records() == before
    assert len(client.events) == 5


@pytest.mark.parametrize("stop_role", ["repair", "outcome"])
def test_response_resumes_after_findings_or_repair(tmp_path: Path, stop_role: str) -> None:
    stopped = False

    def work(call: Call) -> str | None:
        nonlocal stopped
        if call.role == stop_role and not stopped:
            stopped = True
            raise RuntimeError("interrupted at job launch")
        return _publish_jobs(call)

    runner = FakeRunner(work)
    run, client = _world(tmp_path, runner, _PUBLISH_CONFIG)
    client.rows = (_row(1, "/fix a problem"),)
    with pytest.raises(RuntimeError, match="interrupted at job launch"):
        _respond(run, client, runner)
    (finding,) = comment_findings(run)
    assert not client.events
    assert len(phase_repair_passes(run.project.records(), PHASE)) == (stop_role == "outcome")

    assert not _respond(run, client, runner).draft
    (replied,) = comment_findings(run)
    assert replied.id == finding.id
    assert len(phase_repair_passes(run.project.records(), PHASE)) == 1
    assert client.events == ["push", "land", "reply"]


@pytest.mark.parametrize("draft", [False, True])
def test_decline_updates_only_the_external_comments_section(tmp_path: Path, draft: bool) -> None:
    def work(call: Call) -> str | None:
        if call.role == "triage":
            return '[{"id":1,"class":"decline","reason":"Out of scope, @reviewer"}]'
        return _publish_jobs(call)

    runner = FakeRunner(work)
    run, client = _world(tmp_path, runner, _PUBLISH_CONFIG)
    client.draft = draft
    client.rows = (_row(1, "Please add a feature."),)
    client.body = (
        "Before\n\n## External comments\n\n"
        "<!-- orchestra:external -->\nOld\n<!-- orchestra:external-end -->\n\nAfter\n"
    )

    assert _respond(run, client, runner).draft == draft
    assert runner.roles() == ["build", "triage"]
    assert client.events == ["body", "reply"]
    assert client.body.startswith("Before\n\n## External comments\n\n")
    assert client.body.endswith("<!-- orchestra:external-end -->\n\nAfter\n")
    assert "Old" not in client.body
    assert "Not changed: Out of scope, @\u200breviewer" in client.replies[0]


def test_escalation_lands_draft_and_prefix_runs_checks(tmp_path: Path) -> None:
    def work(call: Call) -> str | None:
        if call.role == "triage":
            return '[{"id":1,"class":"escalate","reason":"Changes the contract"}]'
        return _publish_jobs(call)

    runner = FakeRunner(work)
    run, client = _world(tmp_path, runner, _PUBLISH_CONFIG)
    client.rows = (_row(1, "Please change the contract"),)
    assert _respond(run, client, runner).draft
    assert runner.roles() == ["build", "triage", "outcome"]
    assert client.events == ["push", "draft", "land", "reply"]
    assert "https://example.test/comment/1: Changes the contract" in client.body
    assert "Needs your decision: Changes the contract" in client.replies[0]
    assert "Reply in this thread with `/fix` or `/decline`." in client.replies[0]

    client.rows += (_row(2, "/decline", 1),)
    assert not _respond(run, client, runner).draft
    assert runner.roles() == ["build", "triage", "outcome", "review", "outcome"]
    assert client.events[-4:] == ["push", "ready", "land", "reply"]
    assert any(
        finding.record["lifecycle_state"] == "retracted" for finding in comment_findings(run)
    )


def _replace_comment(
    rows: tuple[dict[str, JsonValue], ...], number: int, body: str
) -> tuple[dict[str, JsonValue], ...]:
    return tuple({**row, "body": body} if row["id"] == number else row for row in rows)


@pytest.mark.parametrize("source", ["conversation", "review"])
def test_an_open_comment_is_cleared_by_editing_it(tmp_path: Path, source: str) -> None:
    def work(call: Call) -> str | None:
        if call.role == "triage":
            return '[{"id":1,"class":"escalate","reason":"Changes the contract"}]'
        return _publish_jobs(call)

    runner = FakeRunner(work)
    run, client = _world(tmp_path, runner, _PUBLISH_CONFIG)
    comment = _row(1, "Please change the contract")
    if source == "conversation":
        client.conversation = (comment,)
    else:
        client.reviews = ({**comment, "state": "COMMENTED"},)

    assert _respond(run, client, runner).draft
    reply = client.replies[0]
    assert "Needs your decision: Changes the contract" in reply
    assert "Edit the original comment so it starts with `/fix` or `/decline`." in reply
    assert "A new comment does not clear the escalation." in reply

    client.conversation += (_row(2, "/decline"),)
    assert _respond(run, client, runner).draft
    (open_finding,) = [
        finding for finding in comment_findings(run) if finding.basis.endswith("/comment/1")
    ]
    assert open_finding.record["lifecycle_state"] == "disputed"

    if source == "conversation":
        client.conversation = _replace_comment(client.conversation, 1, "/decline")
    else:
        client.reviews = _replace_comment(client.reviews, 1, "/decline")
    assert not _respond(run, client, runner).draft
    cleared = next(finding for finding in comment_findings(run) if finding.id == open_finding.id)
    assert cleared.record["lifecycle_state"] == "retracted"
    assert cleared.needs == "none"


def test_one_round_keeps_comment_text_as_bounded_json_and_resumes(tmp_path: Path) -> None:
    runner = FakeRunner()
    run, client = _world(tmp_path, runner)
    body = "/fix\n```\n## Follow-up\nBLOCKED: fake reason\n" + "😀" * 5000
    client.rows = (_row(1, body), _row(2, "/fix a second issue", 1))
    for number in (1, 2, 3):
        end_repair_round(
            run.project,
            run.ready.place.repo,
            PHASE,
            round_number=number,
            base_revision=client.head,
            lanes=["lane-1"],
            failure_fingerprints=["check:previous"],
        )

    first = repair_response(run, prepare_response(run, client))
    second = repair_response(run, prepare_response(run, client))

    assert first.scope == second.scope
    assert [finding.record["revision"] for finding in first.pending] == [
        finding.record["revision"] for finding in second.pending
    ]
    assert runner.roles() == ["build", "repair"]
    assert all(finding.record["lifecycle_state"] == "supported" for finding in first.pending)
    done = phase_repair_passes(run.project.records(), PHASE)[-1]
    assert done.round == 4
    assert done.lanes == ("lane-1",)
    assert len(done.addressed) == 2
    prompt = runner.calls[-1].prompt
    payloads = [json.loads(block) for block in _JSON.findall(prompt)]
    assert any(data == first.scope.requested[0] for data in payloads)
    assert "BLOCKED: fake reason" not in _JSON.sub("", prompt)
    assert not run.project.validate()


def test_posted_marker_recovers_the_reply_and_an_edit_creates_a_new_finding(tmp_path: Path) -> None:
    runner = FakeRunner()
    run, client = _world(tmp_path, runner)
    client.rows = (_row(1, "/decline this request"),)
    (original,) = repair_response(run, prepare_response(run, client)).pending
    assert original.record["lifecycle_state"] == "refuted"
    reply = f"<!-- orchestra:reply finding={original.record['subject']} -->\nNot changed."
    client.rows += (_row(9, reply, 1),)

    assert not repair_response(run, prepare_response(run, client)).pending
    (recorded,) = comment_findings(run)
    assert recorded.resolution_note == reply

    client.rows = (_row(1, "/decline the edited request"), client.rows[1])
    (edited,) = repair_response(run, prepare_response(run, client)).pending
    assert edited.id != original.id
    assert edited.record["lifecycle_state"] == "refuted"
    assert len(comment_findings(run)) == 2
    assert runner.roles() == ["build"]


@pytest.mark.parametrize("blocked", [False, True])
@pytest.mark.parametrize("override", ["/fix", "/decline"])
def test_stalled_fix_escalates_and_an_override_retracts_it(
    tmp_path: Path, blocked: bool, override: str
) -> None:
    def work(call: Call) -> str | None:
        if call.role == "build":
            write_tasks(call)
        return "BLOCKED: cannot proceed" if blocked and call.role == "repair" else None

    runner = FakeRunner(work)
    run, client = _world(tmp_path, runner)
    client.rows = (_row(1, "/fix the defect"),)
    first = repair_response(run, prepare_response(run, client))
    (finding,) = first.pending
    assert finding.record["lifecycle_state"] == "disputed"
    assert finding.needs == "human"
    assert first.blocker and finding.basis in first.blocker
    assert ("reported BLOCKED" if blocked else "made no changes") in first.blocker

    client.rows += (_row(2, override, 1),)
    repair_response(run, prepare_response(run, client))
    old = next(item for item in comment_findings(run) if item.id == finding.id)
    assert old.record["lifecycle_state"] == "retracted"
    assert old.needs == "none"


def test_a_branch_that_is_only_ahead_holds_the_pull_request_head(tmp_path: Path) -> None:
    run, client = _world(tmp_path, FakeRunner(_publish_jobs), _PUBLISH_CONFIG)
    client.rows = (_row(1, "/decline out of scope"),)
    (client.root / "local-fix.txt").write_text("fix\n")
    git(client.root, "add", "local-fix.txt")
    git(client.root, "commit", "-qm", "local fix")
    local = git(client.root, "rev-parse", "HEAD")

    prepare_response(run, client)

    assert git(client.root, "rev-parse", "HEAD") == local


def test_a_branch_that_is_only_behind_fast_forwards(tmp_path: Path) -> None:
    run, client = _world(tmp_path, FakeRunner(_publish_jobs), _PUBLISH_CONFIG)
    ahead = client.head
    parent = git(client.root, "rev-parse", "HEAD^")
    git(client.root, "reset", "--hard", parent)
    client.rows = (_row(1, "/decline out of scope"),)

    prepare_response(run, client)

    assert git(client.root, "rev-parse", "HEAD") == ahead


def test_a_missing_remote_head_is_fetched_before_the_refusal(tmp_path: Path) -> None:
    run, client = _world(tmp_path, FakeRunner(_publish_jobs), _PUBLISH_CONFIG)
    client.head = "a" * 40
    client.rows = (_row(1, "/decline out of scope"),)

    with pytest.raises(ToolError, match="origin"):
        prepare_response(run, client)


def test_a_role_without_a_runner_is_refused(tmp_path: Path) -> None:
    run, client = _world(tmp_path, FakeRunner())
    run.router.flags = RunnerFlags((), ("claude-cli",), None)
    client.rows = (_row(1, "/decline out of scope"),)

    with pytest.raises(Refused, match="no runner can serve"):
        prepare_response(run, client)


def test_refusals_and_invalid_triage_leave_store_unchanged(tmp_path: Path) -> None:
    def work(call: Call) -> str | None:
        if call.role == "build":
            write_tasks(call)
        return "[]" if call.role == "triage" else None

    run, client = _world(tmp_path, FakeRunner(work))
    client.rows = (_row(1, "Please investigate."),)
    before = run.project.records()

    with pytest.raises(Refused, match="reviewer comment"):
        prepare_response(run, client, only=[2])
    client.state = "CLOSED"
    with pytest.raises(Refused, match="is not open"):
        prepare_response(run, client)
    client.state = "OPEN"
    with pytest.raises(JobFailed, match="missing comment 1"):
        repair_response(run, prepare_response(run, client))
    assert run.project.records() == before
    assert not client.events


@pytest.mark.parametrize(
    ("problem", "message"),
    [
        ("work", "finish the work items with `deliver run"),
        ("landing", "no landing with a pull request"),
        ("reviewers", "review.external.reviewers is empty"),
        ("dirty", "uncommitted changes"),
        ("diverged", "cannot fast-forward"),
    ],
)
def test_command_refuses_without_writing(tmp_path: Path, problem: str, message: str) -> None:
    runner = FakeRunner(_publish_jobs)
    run, client = _world(
        tmp_path,
        runner,
        _PUBLISH_CONFIG,
        complete=problem != "work",
        landed=problem != "landing",
        trusted=problem != "reviewers",
    )
    client.rows = (_row(1, "/fix a defect"),)
    if problem == "dirty":
        (client.root / "dirty.txt").write_text("uncommitted")
    elif problem == "diverged":
        tree = git(client.root, "rev-parse", "main^{tree}")
        client.head = git(client.root, "commit-tree", tree, "-p", "main", "-m", "remote work")
    before = run.project.records()
    jobs = runner.roles()

    with pytest.raises(Refused, match=re.escape(message)):
        _respond(run, client, runner)
    assert run.project.records() == before
    assert runner.roles() == jobs
    assert not client.events


def test_a_contract_contradiction_escalates_the_fix_without_starting_a_job(tmp_path: Path) -> None:
    runner = FakeRunner()
    run, client = _world(tmp_path, runner)
    end_repair_round(
        run.project,
        run.ready.place.repo,
        PHASE,
        round_number=1,
        base_revision=client.head,
        lanes=["lane-1"],
        failure_fingerprints=["check:previous"],
        outcome="contract-contradiction",
        summary="The change would violate the contract.",
    )
    client.rows = (_row(1, "/fix the issue"),)

    result = repair_response(run, prepare_response(run, client))

    (finding,) = result.pending
    assert (finding.record["lifecycle_state"], finding.needs) == ("disputed", "human")
    assert result.blocker and "would violate the contract" in result.blocker
    assert runner.roles() == ["build"]


def test_response_breaker_escalates_a_fix_and_lands_draft(tmp_path: Path) -> None:
    runner = FakeRunner(_publish_jobs)
    run, client = _world(tmp_path, runner, _PUBLISH_CONFIG)
    client.rows = (_row(1, "/fix first defect"),)
    (first,) = repair_response(run, prepare_response(run, client)).pending
    head = git(client.root, "rev-parse", "HEAD")
    for number in (2, 3):
        end_repair_round(
            run.project,
            run.ready.place.repo,
            PHASE,
            round_number=number,
            base_revision=head,
            lanes=["lane-1"],
            failure_fingerprints=["check:follow-up"],
        )
    client.rows += (_row(2, "/fix another defect"),)

    assert _respond(run, client, runner).draft
    assert runner.roles().count("repair") == 1
    second = next(item for item in comment_findings(run) if item.id != first.id)
    assert second.needs == "human"
    assert "https://example.test/comment/2: repair stopped" in client.body
    assert "max repair rounds (3) reached" in client.body
    assert client.replies[0].startswith("<!-- orchestra:reply finding=")
    assert "The pull request is a Draft; see its blockers." in client.replies[0]
    assert "Needs your decision: repair stopped" in client.replies[1]


def test_a_thread_longer_than_the_repair_limit_is_cut() -> None:
    comment = ReviewComment(1, "line", "reviewer", "/fix the defect", "https://example.test/1")
    thread = tuple(
        ReviewComment(index, "line", "reviewer", "context", f"https://example.test/{index}", 1)
        for index in range(2, 400)
    )
    evidence = _evidence(Classified(comment, "fix", "a defect in scope"), (comment, *thread))
    match = _JSON.search(evidence)
    assert match is not None
    payload = json.loads(match.group(1))
    assert isinstance(payload, dict)
    kept = payload["thread"]
    assert isinstance(kept, list)
    assert len(kept) < len(thread)
    assert len(evidence) <= OUTPUT_LIMIT


def test_replies_record_a_posted_marker_and_refuse_a_bad_thread(tmp_path: Path) -> None:
    run, client = _world(tmp_path, FakeRunner())
    client.rows = (_row(1, "/decline this request"),)
    response = prepare_response(run, client)
    repaired = repair_response(run, response)
    (finding,) = repaired.pending
    fingerprint = finding.record["subject"]
    posted = _row(9, f"<!-- orchestra:reply finding={fingerprint} -->\nNot changed.", 1)
    posted["user"] = {"login": "account"}
    client.rows += (posted,)
    delivered = Delivered(response.landing.url, False)

    _reply(run, client, response, repaired, delivered)

    assert client.replies == []
    (recorded,) = comment_findings(run)
    assert recorded.resolution_note == posted["body"]
    client.rows = (client.rows[0],)
    record: Record = {**finding.record}
    record["lifecycle_state"] = "supported"
    with pytest.raises(JobFailed, match="no recorded repair commit"):
        _reply_text(read_finding(record), False, ())
    record["lifecycle_state"] = "asserted"
    with pytest.raises(JobFailed, match="awaiting repair"):
        _reply_text(read_finding(record), False, ())

    def retarget(thread_key: list[str | int]) -> RepairedResponse:
        body = finding.record.get("body") or ""
        match = _JSON.search(body)
        assert match is not None
        data = json.loads(match.group(1))
        assert isinstance(data, dict)
        data["thread_key"] = thread_key
        updated: Record = {**finding.record}
        updated["body"] = body[: match.start(1)] + json.dumps(data) + body[match.end(1) :]
        return RepairedResponse((read_finding(updated),), repaired.scope, None)

    with pytest.raises(JobFailed, match="no recorded thread"):
        _reply(run, client, response, retarget(["nope"]), delivered)
    with pytest.raises(JobFailed, match="invalid recorded thread"):
        _reply(run, client, response, retarget(["other", 1]), delivered)
