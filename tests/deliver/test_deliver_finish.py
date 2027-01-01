from __future__ import annotations

import io
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest
from canon_support import create
from deliver_run_support import PHASE_CHECKS, REVIEW_PASS, Call, FakeRunner, failed, write_tasks
from deliver_support import PHASE, git, make_world
from fastapi.testclient import TestClient

from dashboard.backend.server.app import create_app
from orchestra.canon.project import Project
from orchestra.canon.workspace import Workspace
from orchestra.conductor.agents import AgentResult, JobRole
from orchestra.conductor.agents.telemetry import read_events
from orchestra.conductor.landing.github_pr import GitHubClient, github_client
from orchestra.stage.deliver import Delivered, deliver
from orchestra.stage.deliver.context import JobFailed
from orchestra.stage.deliver.finish import ClientFor, outcome_section
from orchestra.tools.github import GitHubCheck
from orchestra.views.cli import architecture_context, render_brief

CONFIG = PHASE_CHECKS + '\n[land]\nadapter = "none"\n'
OUTCOME = """## Outcome

### Landed

- a

### Deviations

- none

### Provides

- none

### Deferred

- none

### Met exit criteria

- none
"""


class _NoChecks:
    """A pull request host that never reports a check."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def push_branch(self, remote: str, branch: str) -> None:
        git(self.root, "push", "-q", remote, branch)

    def find_pull_request(self, head: str) -> tuple[int, str] | None:
        return None

    def create_pull_request(
        self, head: str, base: str, title: str, body: str, draft: bool = False
    ) -> tuple[int, str]:
        return 7, "https://github.com/o/r/pull/7"

    def update_pull_request(self, number: int, title: str, body: str) -> None:
        raise AssertionError("no pull request exists to update")

    def pull_request_is_draft(self, number: int) -> bool:
        return False

    def set_pull_request_draft(self, number: int, *, draft: bool) -> None:
        raise AssertionError("no pull request exists to change")

    def head_sha(self, number: int) -> str:
        return git(self.root, "rev-parse", "HEAD")

    def checks(self, number: int) -> tuple[GitHubCheck, ...]:
        raise AssertionError("deliver run waited for pull request checks")


def _behave(call: Call) -> str | AgentResult | None:
    if call.role == "review":
        return REVIEW_PASS
    if call.role == "outcome":
        return OUTCOME
    write_tasks(call)
    return None


def _deliver(repo: Path, runner: FakeRunner, client_for: ClientFor = github_client) -> Delivered:
    return deliver(
        Workspace.resolve(repo),
        repo,
        PHASE,
        stream=io.StringIO(),
        render_brief=render_brief,
        architecture_context=architecture_context,
        adapter_for=lambda spec: runner,
        client_for=client_for,
        cwd=repo,
    )


def _phase_body(project: Project) -> str:
    return project.resolve("score:phase", PHASE).get("body") or ""


def _shape(project: Project) -> Counter[tuple[str, str, str]]:
    return Counter(
        (
            record["record_type"],
            record["subject"],
            f"{record['payload'].get('check', '')}:{record['payload'].get('result', '')}",
        )
        for record in project.records()
    )


def test_a_clean_run_writes_the_outcome_and_lands_ready(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, config=CONFIG)
    runner = FakeRunner(_behave)

    delivered = _deliver(repo, runner)

    assert delivered == Delivered("", False)
    assert runner.roles() == ["build", "review", "outcome"]
    body = _phase_body(project)
    assert body.count("## Outcome") == 1
    assert [name for name in ("## Problem", "## Landing") if name not in body] == []
    assert [record["subject"] for record in project.list("conductor:proof-packet")] == [PHASE]
    log = repo / ".git" / "orchestra" / "deliver" / PHASE / "run.log"
    assert "landing a Ready pull request" in log.read_text()


def test_a_blocked_task_lands_a_draft_that_names_it(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, config=CONFIG)

    def behave(call: Call) -> str | AgentResult | None:
        return "BLOCKED a: R1 is impossible" if call.role == "build" else _behave(call)

    runner = FakeRunner(behave)

    delivered = _deliver(repo, runner)

    assert (delivered.draft, delivered.blocker) == (True, "task a: unspecified: R1 is impossible")
    assert "R1 is impossible" in runner.calls[-1].prompt
    assert "## Outcome" in _phase_body(project)
    assert git(repo, "rev-list", "--count", f"main..phase/{PHASE}") == "1"


def test_a_blocked_repair_with_uncommitted_edits_opens_a_draft(tmp_path: Path) -> None:
    config = PHASE_CHECKS + '\n[land]\nadapter = "github-pr"\n'
    _, repo = make_world(tmp_path, config=config)
    origin = tmp_path / "origin.git"
    git(repo, "init", "-q", "--bare", str(origin))
    git(repo, "remote", "add", "origin", str(origin))

    def behave(call: Call) -> str | AgentResult | None:
        if call.role == "build":
            write_tasks(call)
            (call.cwd / "BROKEN").write_text("x\n")
            return None
        if call.role == "repair":
            (call.cwd / "BROKEN").unlink()
            (call.cwd / "attempt.txt").write_text("x\n")
            return "BLOCKED lane-1: R1 forbids the fix"
        return _behave(call)

    delivered = _deliver(repo, FakeRunner(behave), _NoChecks)

    blocker = "repair lane-1: unspecified: R1 forbids the fix"
    assert delivered == Delivered("https://github.com/o/r/pull/7", True, blocker)
    published = git(origin, "ls-tree", "--name-only", f"phase/{PHASE}").splitlines()
    assert "attempt.txt" not in published
    assert "BROKEN" in published
    log = repo / ".git" / "orchestra" / "deliver" / PHASE / "run.log"
    assert "uncommitted work stays in" in log.read_text()


def _blocked_then(call: Call) -> str | AgentResult | None:
    if call.role == "build":
        return "BLOCKED a: R1 is impossible"
    if call.role == "outcome":
        return OUTCOME.replace("- a\n", "- nothing, R1 is impossible\n")
    return _behave(call)


def _replan(project: Project) -> None:
    planned = project.resolve("score:blueprint", PHASE)
    project.supersede(
        planned["id"],
        record_type="score:blueprint",
        body=(planned.get("body") or "").replace("- base.txt", "- a.txt"),
    )


def test_a_replanned_phase_replaces_the_outcome_of_its_blocked_run(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, config=CONFIG)
    assert _deliver(repo, FakeRunner(_blocked_then)).draft
    assert "R1 is impossible" in _phase_body(project)
    _replan(project)
    runner = FakeRunner(_behave)

    assert _deliver(repo, runner) == Delivered("", False)

    body = _phase_body(project)
    assert body.count("## Outcome") == 1
    assert "impossible" not in body
    assert [name for name in ("## Problem", "## Landing") if name not in body] == []
    assert "impossible" not in runner.calls[-1].prompt


def test_a_blocked_phase_stays_visible_in_the_hub_on_retry(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, config=CONFIG)
    with TestClient(create_app(project)) as client:
        assert client.get("/api/hub").json()["active_phases"] == []

        def blocked(call: Call) -> str | AgentResult | None:
            if call.role == "build":
                assert project.resolve("score:phase", PHASE)["lifecycle_state"] == "in_progress"
            return _blocked_then(call)

        assert _deliver(repo, FakeRunner(blocked)).draft
        before = project.resolve("score:phase", PHASE)
        cards = client.get("/api/hub").json()["active_phases"]
        assert [card["subject"] for card in cards] == [PHASE]

        runner = FakeRunner(_blocked_then)
        assert _deliver(repo, runner).draft

        assert runner.calls == []
        assert project.resolve("score:phase", PHASE) == before
        assert [card["subject"] for card in client.get("/api/hub").json()["active_phases"]] == [
            PHASE
        ]


def test_an_outcome_written_by_hand_is_never_replaced(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, config=CONFIG)
    phase = project.resolve("score:phase", PHASE)
    written = OUTCOME.replace("- a\n", "- written by hand\n")
    project.supersede(
        phase["id"], record_type="score:phase", body=f"{phase.get('body')}\n\n{written}"
    )
    runner = FakeRunner(_behave)

    _deliver(repo, runner)

    assert "outcome" not in runner.roles()
    assert "written by hand" in _phase_body(project)


def test_a_gate_that_does_not_hold_lands_a_draft(tmp_path: Path) -> None:
    _, repo = make_world(tmp_path, config=CONFIG.replace('["clean", "review"]', '["clean"]'))

    delivered = _deliver(repo, FakeRunner(_behave))

    assert delivered.draft
    assert "missing reviewer-pass-at-head" in delivered.blocker
    (event,) = [event for event in read_events(repo, PHASE) if event.kind == "BLOCKED"]
    assert (event.owner, event.fields["reason"]) == ("contract", "gate")


def test_failing_land_checks_land_a_draft(tmp_path: Path) -> None:
    land_level = (
        '\n[checks.ship]\nkind = "static"\ncommand = "false"\n'
        '\n[levels.land]\ntrigger = "land"\nbudget = 60\nchecks = ["ship"]\n'
    )
    _, repo = make_world(tmp_path, config=CONFIG + land_level)

    delivered = _deliver(repo, FakeRunner(_behave))

    assert (delivered.draft, delivered.blocker) == (True, "land checks failed: ship")
    (event,) = [event for event in read_events(repo, PHASE) if event.kind == "BLOCKED"]
    assert (event.owner, event.fields["reason"]) == ("contract", "land-checks")


def _fail_once(role: JobRole) -> Callable[[Call], str | AgentResult | None]:
    stopped: list[JobRole] = []

    def behave(call: Call) -> str | AgentResult | None:
        if call.role == role and not stopped:
            stopped.append(role)
            return failed("killed")
        return _behave(call)

    return behave


@pytest.mark.parametrize("role", ["build", "review", "outcome"])
def test_a_run_stopped_at_a_job_resumes_to_the_same_records(tmp_path: Path, role: JobRole) -> None:
    straight, straight_repo = make_world(tmp_path / "straight", config=CONFIG)
    _deliver(straight_repo, FakeRunner(_behave))
    project, repo = make_world(tmp_path / "stopped", config=CONFIG)
    runner = FakeRunner(_fail_once(role))
    with pytest.raises(JobFailed):
        _deliver(repo, runner)

    assert _deliver(repo, runner) == Delivered("", False)

    assert _shape(project) == _shape(straight)


def test_a_run_stopped_before_the_land_writes_no_second_outcome(tmp_path: Path) -> None:
    straight, straight_repo = make_world(tmp_path / "straight", config=CONFIG)
    _deliver(straight_repo, FakeRunner(_behave))
    project, repo = make_world(tmp_path / "stopped", config=CONFIG)

    def no_client(root: Path) -> GitHubClient:
        raise OSError("killed")

    with pytest.raises(OSError, match="killed"):
        _deliver(repo, FakeRunner(_behave), no_client)
    runner = FakeRunner(_behave)

    assert _deliver(repo, runner) == Delivered("", False)

    assert runner.calls == []
    assert _shape(project) == _shape(straight)


def test_a_phase_already_landed_at_head_is_reported_without_work(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, config=CONFIG)
    _deliver(repo, FakeRunner(_behave))
    head = git(repo, "rev-parse", f"phase/{PHASE}")
    create(
        project,
        "conductor:landing",
        PHASE,
        {"phase": PHASE, "number": 7, "url": "u/7", "head_sha": head, "result": "success"},
    )
    before = _shape(project)
    runner = FakeRunner(_behave)

    assert _deliver(repo, runner) == Delivered("u/7", False)

    assert runner.calls == []
    assert _shape(project) == before


def test_the_log_says_why_a_run_stopped(tmp_path: Path) -> None:
    _, repo = make_world(tmp_path, config=CONFIG)

    with pytest.raises(JobFailed):
        _deliver(repo, FakeRunner(_fail_once("review")))

    log = (repo / ".git" / "orchestra" / "deliver" / PHASE / "run.log").read_text()
    assert "JobFailed: review job for ph failed with error kind crash: killed" in log


def test_a_ready_land_does_not_wait_for_pull_request_checks(tmp_path: Path) -> None:
    config = PHASE_CHECKS + '\n[land]\nadapter = "github-pr"\nmerge = "human"\n'
    project, repo = make_world(tmp_path, config=config)
    origin = tmp_path / "origin.git"
    git(repo, "init", "-q", "--bare", str(origin))
    git(repo, "remote", "add", "origin", str(origin))

    delivered = _deliver(repo, FakeRunner(_behave), _NoChecks)

    assert delivered == Delivered("https://github.com/o/r/pull/7", False)
    (landing,) = project.list("conductor:landing")
    assert landing["payload"]["result"] == "pending"
    log = (repo / ".git" / "orchestra" / "deliver" / PHASE / "run.log").read_text()
    assert "pull request checks were not awaited" in log
    again = FakeRunner(_behave)
    assert _deliver(repo, again, _NoChecks) == delivered
    assert again.calls == []


def test_the_outcome_keeps_only_its_own_section() -> None:
    reply = f"Here it is.\n\n```markdown\n{OUTCOME}```\n"

    assert outcome_section(reply) == OUTCOME
    assert outcome_section(f"{OUTCOME}\n## Notes\n\nmore\n") == OUTCOME


def test_an_outcome_heading_glued_to_the_reply_text_is_found() -> None:
    assert outcome_section(f"I checked the diff.{OUTCOME}") == OUTCOME


def test_an_empty_met_exit_criteria_section_says_none() -> None:
    reply = OUTCOME.removesuffix("- none\n")

    assert outcome_section(reply) == reply + "none\n"


def test_an_outcome_without_its_subsections_is_a_failed_job() -> None:
    with pytest.raises(JobFailed, match="Deviations, Provides, Deferred, Met exit criteria"):
        outcome_section("## Outcome\n\n### Landed\n\n- a\n")


def test_outcome_job_corrects_an_invalid_first_reply(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, config=CONFIG)
    bad = OUTCOME.replace("### Deviations\n\n- none", "### Deviations\n\n- Untagged")

    def behave(call: Call) -> str | AgentResult | None:
        if call.role != "outcome":
            return _behave(call)
        if "## Problems to correct" not in call.prompt:
            return bad
        assert bad.strip() in call.prompt
        assert "untagged deviation 'Untagged'" in call.prompt
        return OUTCOME

    runner = FakeRunner(behave)
    assert _deliver(repo, runner) == Delivered("", False)
    assert runner.roles().count("outcome") == 2
    assert "Untagged" not in _phase_body(project)


def test_a_tagged_deviation_is_recorded_from_the_first_reply(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, config=CONFIG)
    tagged = "### Deviations\n\n- [code] The driver keeps the old name.\n"

    def behave(call: Call) -> str | AgentResult | None:
        if call.role == "outcome":
            return OUTCOME.replace("### Deviations\n\n- none\n", tagged)
        return _behave(call)

    runner = FakeRunner(behave)

    assert _deliver(repo, runner) == Delivered("", False)

    assert runner.roles().count("outcome") == 1
    assert tagged in _phase_body(project)


def test_invalid_outcomes_leave_the_phase_body_untouched_and_can_resume(tmp_path: Path) -> None:
    project, repo = make_world(tmp_path, config=CONFIG)
    before = _phase_body(project)

    def behave(call: Call) -> str | AgentResult | None:
        if call.role == "outcome":
            return OUTCOME.replace("### Deviations\n\n- none", "### Deviations\n\n- Untagged")
        return _behave(call)

    runner = FakeRunner(behave)
    with pytest.raises(JobFailed, match="untagged deviation 'Untagged'"):
        _deliver(repo, runner)
    assert runner.roles().count("outcome") == 2
    assert _phase_body(project) == before

    retry = FakeRunner(_behave)
    assert _deliver(repo, retry) == Delivered("", False)
    assert retry.roles() == ["outcome"]
    assert "## Outcome" in _phase_body(project)
