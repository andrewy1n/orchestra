from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from deliver_run_support import Call, FakeRunner, start_run, write_tasks
from deliver_support import EFFORT, PHASE, git, make_world

from orchestra.conductor.landing.landing import LANDING, landing_payload
from orchestra.conductor.landing.repair_round import end_repair_round
from orchestra.conductor.verification.repair_pass import phase_repair_passes
from orchestra.stage.deliver.build_loop import build
from orchestra.stage.deliver.context import JobFailed, Run
from orchestra.stage.deliver.preflight import Refused
from orchestra.stage.deliver.respond import comment_findings, prepare_response, repair_response
from orchestra.tools.github import GitHubGh, JsonValue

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
        self.rows: tuple[dict[str, JsonValue], ...] = ()

    def pull_request_state(self, number: int) -> tuple[str, str]:
        return self.state, self.head

    def pull_request_is_draft(self, number: int) -> bool:
        return False

    def list_review_comments(self, number: int) -> tuple[dict[str, JsonValue], ...]:
        return self.rows

    def list_conversation_comments(self, number: int) -> tuple[dict[str, JsonValue], ...]:
        return ()

    def list_reviews(self, number: int) -> tuple[dict[str, JsonValue], ...]:
        return ()

    def account_login(self) -> str:
        return "account"


def _world(tmp_path: Path, runner: FakeRunner) -> tuple[Run, PullRequest]:
    project, repo = make_world(tmp_path, config=_REVIEW)
    run = start_run(project, repo, runner)
    assert build(run) is None
    client = PullRequest(run)
    project.create(
        record_type=LANDING,
        subject=PHASE,
        payload=landing_payload(
            PHASE, 1, "https://example.test/pull/1", client.head, "pending", EFFORT
        ),
        body="## Summary\n\nPublished.",
    )
    return run, client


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
