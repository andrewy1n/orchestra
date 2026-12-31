from __future__ import annotations

import itertools
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from canon_support import create, make_project
from conftest import REPO_ROOT

from orchestra.canon.types import JsonObject, Record
from orchestra.conductor.agents.runs import DeliverRun, StoppedRun
from orchestra.conductor.phases.progress.attention import (
    NEEDS_ORDER,
    NeedsYouItem,
    ideas_needs_items,
    needs_you_items,
)
from orchestra.conductor.phases.progress.phase_progress import PhasePullRequest, PullRequestState
from orchestra.views.read.status_scope import status_count

EFFORT = "e"
PHASE = "p1"
SKILLS = {"plan", "deliver", "close", "triage-ideas"}
_CLOCK = itertools.count()


def _record(
    record_type: str, subject: str, payload: JsonObject, state: str = "active", body: str = ""
) -> Record:
    n = next(_CLOCK)
    return {
        "id": f"<{record_type}:{subject}-{n}>",
        "record_type": record_type,
        "subject": subject,
        "payload": payload,
        "lifecycle_state": state,
        "relationships": {},
        "revision": f"r{n}",
        "recorded_at": f"2026-11-01T00:{n // 60 % 60:02d}:{n % 60:02d}Z",
        "derived": {"write_order": n},
        "body": body,
    }


def _phase(
    state: str = "in_progress",
    slug: str = PHASE,
    body: str = "",
    milestone: str = "",
    effort: str = EFFORT,
) -> Record:
    payload: JsonObject = {"title": slug.upper(), "ordinal": 1, "effort": effort}
    if milestone:
        payload["milestone"] = milestone
    return _record("score:phase", slug, payload, state, body)


def _landing(result: str, number: int = 7) -> Record:
    return _record(
        "conductor:landing",
        PHASE,
        {
            "phase": PHASE,
            "effort": EFFORT,
            "number": number,
            "url": f"https://github.com/o/r/pull/{number}",
            "head_sha": "a" * 40,
            "result": result,
        },
        "recorded",
    )


def _blueprint() -> Record:
    return _record("score:blueprint", PHASE, {"phase": PHASE, "effort": EFFORT})


def _work_item(state: str) -> Record:
    return _record(
        "score:work-item",
        f"task-{state}",
        {"title": "Task", "phase": PHASE, "effort": EFFORT, "assignee": ""},
        state,
    )


def _pull_request(state: PullRequestState, number: int = 7) -> dict[str, PhasePullRequest]:
    return {PHASE: PhasePullRequest(number, f"https://github.com/o/r/pull/{number}", state)}


def _items(
    records: list[Record],
    pull_requests: dict[str, PhasePullRequest] | None = None,
    gate_missing: dict[str, tuple[str, ...]] | None = None,
    branch_merged: tuple[str, ...] = (),
    stopped_runs: dict[str, StoppedRun] | None = None,
) -> list[NeedsYouItem]:
    return needs_you_items(
        records,
        EFFORT,
        pull_requests=pull_requests or {},
        gate_missing=gate_missing or {},
        branch_merged=branch_merged,
        stopped_runs=stopped_runs or {},
    )


def _kinds(records: list[Record], state: PullRequestState | None = None) -> list[str]:
    return [item.kind for item in _items(records, _pull_request(state) if state else None)]


def test_an_open_pull_request_waits_for_a_merge() -> None:
    [item] = _items([_phase()], _pull_request("open"))

    assert (item.kind, item.id, item.effort, item.phase) == (
        "pr-awaiting-merge",
        "pr-awaiting-merge:p1",
        EFFORT,
        PHASE,
    )
    assert item.title == "Merge PR #7: P1"
    assert item.href == "#/phase/e/p1"
    assert "`close p1`" in item.prompt
    assert item.updated_at is not None


def test_a_closed_pull_request_needs_no_merge() -> None:
    assert _kinds([_phase(), _landing("success")], "closed") == []


@pytest.mark.parametrize("state", [None, "unknown"])
def test_without_a_live_state_a_landed_pull_request_still_needs_a_check(
    state: PullRequestState | None,
) -> None:
    listed = _pull_request(state) if state else None

    [item] = _items([_phase(), _landing("success")], listed)

    assert (item.kind, item.title) == ("pr-awaiting-merge", "Check PR #7: P1")
    assert "unknown" in item.text
    assert "`close p1`" in item.prompt


def test_without_a_live_state_a_merged_branch_waits_for_close() -> None:
    [item] = _items([_phase(), _landing("success")], branch_merged=(PHASE,))

    assert item.kind == "merged-awaiting-close"
    assert "unknown" in item.text
    assert "`close p1`" in item.prompt


def test_without_a_live_state_or_a_landing_there_is_no_pull_request_item() -> None:
    assert _items([_phase()], branch_merged=(PHASE,)) == []


def test_a_merged_pull_request_waits_for_close() -> None:
    [item] = _items([_phase()], _pull_request("merged"))

    assert (item.kind, item.id, item.href) == (
        "merged-awaiting-close",
        "merged-awaiting-close:p1",
        "#/phase/e/p1",
    )
    assert "`close p1`" in item.prompt


@pytest.mark.parametrize("state", ["open", "merged", "draft"])
@pytest.mark.parametrize("lifecycle", ["done", "withdrawn"])
def test_a_finished_phase_has_no_pull_request_item(state: PullRequestState, lifecycle: str) -> None:
    assert _kinds([_phase(lifecycle), _landing("blocked")], state) == []


def test_a_draft_pull_request_lists_the_missing_gate_terms() -> None:
    missing = {PHASE: ("missing work-items-done: a", "missing reviewer-pass-at-head")}

    [item] = _items([_phase()], _pull_request("draft"), missing)

    assert item.kind == "draft-pr-blockers"
    assert item.text == "missing work-items-done: a; missing reviewer-pass-at-head"
    assert item.href == "#/phase/e/p1"
    assert "`deliver p1`" in item.prompt


@pytest.mark.parametrize(
    ("missing", "text"),
    [
        pytest.param({PHASE: ()}, "No gate term is missing.", id="none-missing"),
        pytest.param({}, "The missing gate terms are not available.", id="not-read"),
    ],
)
def test_a_draft_says_when_it_has_no_gate_terms(
    missing: dict[str, tuple[str, ...]], text: str
) -> None:
    [item] = _items([_phase()], _pull_request("draft"), missing)

    assert item.text == text


@pytest.mark.parametrize("state", [None, "unknown"])
def test_a_blocked_landing_stands_for_a_draft_without_a_pr_state(
    state: PullRequestState | None,
) -> None:
    records = [_phase(), _landing("success", 6), _landing("blocked")]

    assert _kinds(records, state) == ["draft-pr-blockers"]


def test_only_the_latest_landing_with_a_pr_number_decides_a_draft() -> None:
    assert _kinds([_phase(), _landing("blocked"), _landing("success")]) == ["pr-awaiting-merge"]
    assert _kinds([_phase(), _landing("blocked"), _landing("fail", 0)]) == ["draft-pr-blockers"]


def test_a_listed_pr_state_wins_over_a_blocked_landing() -> None:
    assert _kinds([_phase(), _landing("blocked")], "open") == ["pr-awaiting-merge"]
    assert _kinds([_phase(), _landing("blocked")], "closed") == []


def test_a_planned_phase_with_a_blueprint_waits_for_review() -> None:
    [item] = _items([_phase("planned"), _blueprint(), _work_item("planned")])

    assert (item.kind, item.phase, item.href) == ("blueprint-review", PHASE, "#/phase/e/p1")
    assert "`plan p1`" in item.prompt
    assert "`deliver p1`" in item.prompt


@pytest.mark.parametrize(
    "records",
    [
        pytest.param([_phase("planned")], id="no-blueprint"),
        pytest.param([_phase("in_progress"), _blueprint()], id="phase-started"),
        pytest.param(
            [_phase("planned"), _blueprint(), _work_item("planned"), _work_item("in_progress")],
            id="work-item-started",
        ),
        pytest.param([_phase("planned"), _blueprint(), _work_item("done")], id="work-item-done"),
    ],
)
def test_no_blueprint_review_without_an_unstarted_blueprint(records: list[Record]) -> None:
    assert _kinds(records) == []


def test_untriaged_ideas_make_one_project_item() -> None:
    ideas = [_record("composer:idea", name, {"status": "open"}) for name in ("a", "b")]

    [item] = ideas_needs_items(ideas)

    assert (item.kind, item.id, item.effort, item.phase) == (
        "ideas-to-triage",
        "ideas-to-triage",
        "",
        "",
    )
    assert (item.title, item.href) == ("Triage 2 ideas", "#/ideas")
    assert "`triage-ideas`" in item.prompt


def test_the_ideas_item_is_absent_at_zero() -> None:
    assert ideas_needs_items([]) == []


def test_the_ideas_item_names_only_the_area() -> None:
    [item] = ideas_needs_items([_record("composer:idea", "a", {"status": "open"})])
    assert item.text == "1 open idea has no area."
    assert "kind" not in item.text


def test_needs_you_counts_only_open_ideas_with_no_area(tmp_path: Path) -> None:
    project = make_project(tmp_path / "repo")
    create(project, "composer:area", "dash", {"title": "Dash"}, "## Scope\n\nx")
    project.create(
        record_type="composer:idea", subject="placed", payload={"status": "open", "area": "dash"}
    )
    assert status_count(project) == 0
    project.create(record_type="composer:idea", subject="loose", payload={"status": "open"})
    assert status_count(project) == 1
    project.create(
        record_type="composer:idea",
        subject="closed",
        payload={"status": "dismissed", "dismissed_reason": "wont-do"},
    )
    assert status_count(project) == 1


def _stopped(cause: str = "repair-stalled", in_a_row: int = 1) -> dict[str, StoppedRun]:
    started = datetime(2026, 11, 2, 10, tzinfo=UTC)
    run = DeliverRun(
        phase=PHASE,
        run_id="r1",
        started_at=started,
        ended_at=started + timedelta(minutes=30),
        outcome="stopped",
        cause=cause,
        detail="max repair rounds (3) reached",
    )
    return {PHASE: StoppedRun(run=run, in_a_row=in_a_row)}


def test_a_stopped_run_needs_you_with_its_cause_and_reason() -> None:
    [item] = _items([_phase()], stopped_runs=_stopped(in_a_row=3))

    assert (item.kind, item.id, item.phase) == ("run-stopped", "run-stopped:p1", PHASE)
    assert item.title == "Repair stopped: P1"
    assert item.text == "max repair rounds (3) reached. The last 3 runs stopped."
    assert "max repair rounds (3) reached" in item.prompt
    assert "`deliver p1`" in item.prompt
    assert item.updated_at == datetime(2026, 11, 2, 10, 30, tzinfo=UTC)


def test_a_stopped_run_replaces_the_draft_item_and_keeps_its_gate_terms() -> None:
    missing = {PHASE: ("missing work-items-done: a",)}

    [item] = _items([_phase()], _pull_request("draft"), missing, stopped_runs=_stopped())

    assert item.kind == "run-stopped"
    assert item.details == ("max repair rounds (3) reached", "missing work-items-done: a")


def test_a_stopped_run_keeps_the_merge_item_of_an_open_pull_request() -> None:
    items = _items([_phase()], _pull_request("open"), stopped_runs=_stopped())

    assert [item.kind for item in items] == ["run-stopped", "pr-awaiting-merge"]


def test_a_run_that_stopped_before_the_phase_started_replaces_the_blueprint_review() -> None:
    records = [_phase("planned"), _blueprint(), _work_item("planned")]

    items = _items(records, stopped_runs=_stopped("dependency"))

    assert [item.kind for item in items] == ["run-stopped"]


@pytest.mark.parametrize(
    ("lifecycle", "state"), [("done", None), ("withdrawn", None), ("in_progress", "merged")]
)
def test_an_old_stopped_run_needs_nothing(lifecycle: str, state: PullRequestState | None) -> None:
    listed = _pull_request(state) if state else None

    items = _items([_phase(lifecycle)], listed, stopped_runs=_stopped())

    assert "run-stopped" not in [item.kind for item in items]


def test_an_unmet_milestone_needs_nothing() -> None:
    milestone = _record(
        "score:milestone",
        "m1",
        {"title": "Cutover", "ordinal": 1, "effort": EFFORT},
        "planned",
        "## Exit criteria\n\n- It ships.\n",
    )
    outcome = "## Outcome\n\n### Landed\n\nThe work.\n"

    assert _kinds([milestone, _phase("done", body=outcome, milestone="m1")]) == []


def test_items_of_another_effort_are_left_out() -> None:
    records = [_phase("planned", effort="other"), _blueprint()]

    assert _items(records, _pull_request("open")) == []


def test_the_old_attention_sources_are_not_needs_you_items() -> None:
    records = [
        _phase(),
        _record("score:continuity-question", EFFORT, {"scope": "x", "blocking": True}, "open"),
        _record(
            "tuner:finding", "f1", {"effort": EFFORT, "needs": "human", "claim": "c"}, "asserted"
        ),
        _record(
            "tuner:check-run",
            "manual-a",
            {
                "phase": PHASE,
                "effort": EFFORT,
                "criterion_id": "R1",
                "method": "manual",
                "result": "pass",
                "signed_by": "",
                "revision": "a" * 40,
            },
            "recorded",
        ),
        _record(
            "conductor:assessment",
            PHASE,
            {"effort": EFFORT, "phase": PHASE, "requirement": "R1", "status": "blocked"},
        ),
        _record(
            "conductor:integration-report",
            PHASE,
            {"effort": EFFORT, "phase": PHASE, "result": "fail"},
        ),
    ]

    assert _items(records) == []


def test_each_prompt_names_only_a_current_skill() -> None:
    items = [
        *_items([_phase()], stopped_runs=_stopped()),
        *_items([_phase()], _pull_request("open")),
        *_items([_phase()], _pull_request("merged")),
        *_items([_phase()], _pull_request("draft")),
        *_items([_phase("planned"), _blueprint()]),
        *ideas_needs_items([_record("composer:idea", "a", {"status": "open"})]),
    ]

    assert [item.kind for item in items] == list(NEEDS_ORDER)
    assert {path.parent.name for path in (REPO_ROOT / "skills").glob("*/SKILL.md")} >= SKILLS
    for item in items:
        named = {command.split()[0] for command in re.findall(r"`([^`]+)`", item.prompt)}
        assert named and named <= SKILLS, item.prompt
