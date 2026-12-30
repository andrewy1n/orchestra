from __future__ import annotations

import json
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import NoReturn

import pytest
from canon_support import create, make_project, seed_effort
from conftest import git
from fastapi.testclient import TestClient

from dashboard.backend.server import schemas
from dashboard.backend.server.app import create_app
from dashboard.backend.server.pull_requests import PullRequestCache
from orchestra.canon.project import Project
from orchestra.canon.types import JsonObject
from orchestra.conductor.phases.progress.phase_progress import PhasePullRequest
from orchestra.config.project_config import ProjectConfigError
from orchestra.tools import JsonValue, RunFn
from orchestra.tools.github import GitHubGh, GitHubPullRequest
from orchestra.tools.testing import ScriptedRun
from orchestra.views.read.pull_requests import phase_pull_request

EFFORT = "alpha"
PHASE = "p1"
URL = "https://github.com/o/r/pull/"
BODY = "## Problem\n\nP\n\n## Approach\n\nA\n\n## Exit criteria\n\nE\n"
CONFIG = '[verify.unit]\nrunner = ["true", "{tests}", "{report}"]\n'
GITHUB_PR = CONFIG + '\n[land]\nadapter = "github-pr"\nmerge = "human"\n'
LIST_ARGV = (
    "gh",
    "pr",
    "list",
    "--state",
    "all",
    "--limit",
    "200",
    "--json",
    "number,state,isDraft,mergedAt,url,headRefName,headRefOid,isCrossRepository,title,additions,deletions",
)


def _row(
    number: int,
    state: str = "OPEN",
    *,
    branch: str = f"phase/{PHASE}",
    draft: bool = False,
    merged_at: str | None = None,
    fork: bool = False,
) -> JsonObject:
    return {
        "number": number,
        "state": state,
        "isDraft": draft,
        "mergedAt": merged_at,
        "url": f"{URL}{number}",
        "headRefName": branch,
        "headRefOid": "abc",
        "isCrossRepository": fork,
        "title": "feat: add filters",
        "additions": 120,
        "deletions": 14,
    }


class FakeGh(ScriptedRun):
    def __init__(self, *rows: JsonValue) -> None:
        super().__init__(GitHubGh, {}, GitHubGh.min_version)
        self.answer(*rows)

    def answer(self, *rows: JsonValue) -> None:
        self._responses[LIST_ARGV] = json.dumps(rows)

    def break_output(self) -> None:
        self._responses[LIST_ARGV] = "not json"

    @property
    def lists(self) -> int:
        return self.calls.count(LIST_ARGV)


class Background:
    def __init__(self) -> None:
        self.pending: list[Callable[[], None]] = []

    def __call__(self, work: Callable[[], None]) -> None:
        self.pending.append(work)

    def run(self) -> None:
        while self.pending:
            self.pending.pop(0)()


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Dashboard:
    def __init__(self, project: Project, run: RunFn) -> None:
        self.clock = Clock()
        self.background = Background()
        self.cache = PullRequestCache(
            project.project_root, run=run, clock=self.clock, start=self.background
        )
        self.client = TestClient(create_app(project, self.cache.current))

    def refresh(self) -> None:
        self.token()
        self.background.run()

    def token(self) -> str:
        response = self.client.get("/api/token")
        assert response.status_code == 200, response.text
        return schemas.TokenResponse.model_validate(response.json()).token

    def snapshot(self) -> schemas.SnapshotResponse:
        response = self.client.get("/api/snapshot")
        assert response.status_code == 200, response.text
        return schemas.SnapshotResponse.model_validate(response.json())

    def summaries(self) -> dict[str, schemas.PhaseSummary]:
        [effort] = self.snapshot().efforts
        return {phase.subject: phase for phase in effort.phases}

    def pull_request(self, phase: str = PHASE) -> tuple[int, str, str] | None:
        found = self.summaries()[phase].pull_request
        return None if found is None else (found.number, found.url, found.state)

    def phase(self) -> schemas.Progress:
        response = self.client.get(f"/api/phase?effort={EFFORT}&phase={PHASE}")
        assert response.status_code == 200, response.text
        progress = schemas.PhaseResponse.model_validate(response.json()).progress
        assert progress is not None
        return progress

    def hub(self) -> schemas.Progress:
        response = self.client.get("/api/hub")
        assert response.status_code == 200, response.text
        [item] = schemas.HubResponse.model_validate(response.json()).active_phases
        assert item.progress is not None
        return item.progress


@pytest.fixture
def project(tmp_path: Path) -> Project:
    project = make_project(tmp_path / "repo")
    root = project.project_root
    (root / "orchestra.toml").write_text(GITHUB_PR, encoding="utf-8")
    git(root, "add", "orchestra.toml")
    git(root, "commit", "-qm", "base")
    seed_effort(project, EFFORT)
    [record] = [row for row in project.list("score:phase") if row["subject"] == PHASE]
    project.update(record["id"], body=f"{record.get('body') or ''}\n## Landing\n")
    return project


def _start(project: Project) -> None:
    [record] = [row for row in project.list("score:phase") if row["subject"] == PHASE]
    project.update(record["id"], transition="in_progress")


def _phase(project: Project, subject: str, body: str = BODY, *states: str) -> None:
    record = create(
        project,
        "score:phase",
        subject,
        {"title": subject, "ordinal": 2, "effort": EFFORT},
        body,
    )
    for state in states:
        record = project.update(record["id"], transition=state)


def _landing(project: Project, number: int, phase: str = PHASE) -> None:
    create(
        project,
        "conductor:landing",
        phase,
        {
            "phase": phase,
            "effort": EFFORT,
            "number": number,
            "url": f"{URL}{number}",
            "head_sha": "abc",
            "result": "success",
        },
    )


@pytest.mark.parametrize(
    ("row", "state", "merged_at", "stage"),
    [
        (_row(7), "open", None, "plan"),
        (_row(7, draft=True), "draft", None, "plan"),
        (
            _row(7, "MERGED", merged_at="2026-01-02T03:04:05Z"),
            "merged",
            "2026-01-02T03:04:05+00:00",
            "close",
        ),
        (_row(7, "CLOSED"), "closed", None, "plan"),
        (_row(8, branch="other"), "unknown", None, "plan"),
    ],
    ids=["open", "draft", "merged", "closed", "unknown"],
)
def test_each_pull_request_state_reaches_the_snapshot_the_hub_and_the_phase(
    project: Project, row: JsonObject, state: str, merged_at: str | None, stage: str
) -> None:
    _start(project)
    _landing(project, 7)
    dashboard = Dashboard(project, FakeGh(row))

    dashboard.refresh()

    summary = dashboard.summaries()[PHASE].pull_request
    assert summary is not None
    assert summary.model_dump(mode="json") == {
        "number": 7,
        "url": f"{URL}7",
        "state": state,
        "merged_at": merged_at,
    }
    for progress in (dashboard.hub(), dashboard.phase()):
        assert progress.pull_request == summary
        assert progress.current == stage


def test_a_phase_body_without_a_landing_section_shows_no_pull_request(project: Project) -> None:
    _phase(project, "bare", BODY)
    dashboard = Dashboard(project, FakeGh(_row(3, branch="phase/bare"), _row(9)))

    dashboard.refresh()

    assert dashboard.pull_request("bare") is None


def test_a_phase_body_without_a_landing_section_reports_its_recorded_pull_request_unknown(
    project: Project,
) -> None:
    _phase(project, "bare", BODY)
    _landing(project, 7, "bare")
    dashboard = Dashboard(project, FakeGh(_row(7, branch="phase/bare")))

    dashboard.refresh()

    assert dashboard.pull_request("bare") == (7, f"{URL}7", "unknown")


def test_a_phase_without_a_landing_matches_its_branch_and_prefers_the_open_pull_request(
    project: Project,
) -> None:
    dashboard = Dashboard(project, FakeGh(_row(4, "CLOSED"), _row(3), _row(2, "MERGED")))

    dashboard.refresh()

    assert dashboard.pull_request() == (3, f"{URL}3", "open")


def test_a_branch_alone_never_matches_a_merged_or_closed_pull_request(
    project: Project,
) -> None:
    dashboard = Dashboard(project, FakeGh(_row(2, "MERGED"), _row(4, "CLOSED")))

    dashboard.refresh()

    assert dashboard.pull_request() is None


def test_a_dashboard_root_in_a_linked_worktree_still_matches_the_phase_repository(
    project: Project, tmp_path: Path
) -> None:
    _phase(project, "p2", BODY + f"\n## Landing\n\nRepo: {project.project_root}\n")
    linked = tmp_path / "linked"
    git(project.project_root, "worktree", "add", "-q", "-b", "linked", str(linked))
    records = project.records()
    [record] = [row for row in records if row["subject"] == "p2"]
    listed = GitHubPullRequest(
        6, f"{URL}6", "OPEN", False, None, "phase/p2", "abc", "feat: add filters", 120, 14
    )

    found = phase_pull_request(records, record, linked, (listed,))

    assert found == PhasePullRequest(6, f"{URL}6", "open")


def test_the_landing_number_wins_over_the_branch(project: Project) -> None:
    _landing(project, 5)
    dashboard = Dashboard(project, FakeGh(_row(6), _row(5, "CLOSED", branch="renamed")))

    dashboard.refresh()

    assert dashboard.pull_request() == (5, f"{URL}5", "closed")


def test_a_landing_section_branch_replaces_the_default_branch(project: Project) -> None:
    _phase(project, "p2", BODY + "\n## Landing\n\nBranch: feature/two\n")
    dashboard = Dashboard(project, FakeGh(_row(6, branch="feature/two")))

    dashboard.refresh()

    assert dashboard.pull_request("p2") == (6, f"{URL}6", "open")


def test_a_phase_that_lands_in_another_repository_takes_no_state_from_this_one(
    project: Project, tmp_path: Path
) -> None:
    _phase(project, "p2", BODY + f"\n## Landing\n\nRepo: {tmp_path / 'elsewhere'}\n")
    _landing(project, 6, "p2")
    dashboard = Dashboard(project, FakeGh(_row(6, "MERGED", branch="phase/p2")))

    dashboard.refresh()

    assert dashboard.pull_request("p2") == (6, f"{URL}6", "unknown")


def test_a_fork_pull_request_is_ignored(project: Project) -> None:
    dashboard = Dashboard(project, FakeGh(_row(9, "MERGED", fork=True)))

    dashboard.refresh()

    assert dashboard.pull_request() is None


def test_a_done_phase_reports_its_landing_pull_request_as_merged(project: Project) -> None:
    _phase(project, "p2", BODY, "in_progress", "done")
    _landing(project, 3, "p2")
    dashboard = Dashboard(project, FakeGh(_row(3, "CLOSED", branch="phase/p2")))

    dashboard.refresh()

    assert dashboard.pull_request("p2") == (3, f"{URL}3", "merged")


@pytest.mark.parametrize(
    "error",
    [FileNotFoundError("gh"), subprocess.TimeoutExpired("gh", 30.0)],
    ids=["missing", "timeout"],
)
def test_a_missing_or_hung_gh_gives_unknown_and_fails_no_request(
    project: Project, error: Exception
) -> None:
    def fail(*_args: object, **_kwargs: object) -> NoReturn:
        raise error

    _start(project)
    _landing(project, 7)
    dashboard = Dashboard(project, fail)
    before = dashboard.token()
    assert dashboard.cache.state() == "loading"

    dashboard.background.run()

    assert dashboard.cache.state() == "unavailable"
    assert dashboard.pull_request() == (7, f"{URL}7", "unknown")
    assert dashboard.hub().pull_request == dashboard.phase().pull_request
    assert dashboard.token() == before
    [effort] = dashboard.snapshot().efforts
    assert [need.kind for need in effort.needs_you] == ["pr-awaiting-merge"]


def test_a_failed_refresh_drops_the_earlier_answer_and_a_later_one_restores_it(
    project: Project,
) -> None:
    _landing(project, 7)
    gh = FakeGh(_row(7))
    dashboard = Dashboard(project, gh)
    unanswered = dashboard.token()
    dashboard.background.run()
    answered = dashboard.token()
    assert dashboard.cache.state() == "available"

    gh.break_output()
    dashboard.clock.now += 60
    dashboard.refresh()

    assert dashboard.cache.state() == "unavailable"
    assert dashboard.pull_request() == (7, f"{URL}7", "unknown")
    assert dashboard.token() == unanswered != answered

    gh.answer(_row(7))
    dashboard.clock.now += 60
    dashboard.refresh()

    assert dashboard.cache.state() == "available"
    assert dashboard.pull_request() == (7, f"{URL}7", "open")
    assert dashboard.token() == answered


@pytest.mark.parametrize(
    "config",
    [CONFIG, CONFIG + '\n[land]\nadapter = "none"\n'],
    ids=["no-land-section", "none-adapter"],
)
def test_gh_is_not_called_when_the_land_adapter_is_not_github_pr(
    project: Project, config: str
) -> None:
    (project.project_root / "orchestra.toml").write_text(config, encoding="utf-8")
    _landing(project, 7)
    gh = FakeGh(_row(7))
    dashboard = Dashboard(project, gh)

    dashboard.refresh()

    assert gh.calls == []
    assert dashboard.cache.state() == "off"
    assert dashboard.pull_request() == (7, f"{URL}7", "unknown")


@pytest.mark.parametrize("config", [None, "not = [toml"], ids=["missing", "invalid"])
def test_a_broken_project_config_raises_from_the_refresh_and_fails_no_request(
    project: Project, config: str | None
) -> None:
    path = project.project_root / "orchestra.toml"
    path.unlink()
    if config is not None:
        path.write_text(config, encoding="utf-8")
    gh = FakeGh(_row(7))
    dashboard = Dashboard(project, gh)
    dashboard.token()

    with pytest.raises(ProjectConfigError):
        dashboard.background.run()

    assert gh.calls == []
    assert dashboard.token()


def test_a_push_to_a_listed_pull_request_keeps_the_token(project: Project) -> None:
    _landing(project, 7)
    gh = FakeGh(_row(7))
    dashboard = Dashboard(project, gh)
    dashboard.refresh()
    before = dashboard.token()

    gh.answer({**_row(7), "headRefOid": "def"})
    dashboard.clock.now += 60
    dashboard.refresh()

    assert gh.lists == 2
    assert dashboard.token() == before


def test_a_new_title_changes_the_token(project: Project) -> None:
    gh = FakeGh(_row(7))
    dashboard = Dashboard(project, gh)
    dashboard.refresh()
    before = dashboard.token()

    gh.answer(_row(7) | {"title": "fix: repair filters"})
    dashboard.clock.now += 60
    dashboard.refresh()

    assert dashboard.token() != before


def test_an_answer_is_reused_for_sixty_seconds(project: Project) -> None:
    _landing(project, 7)
    gh = FakeGh(_row(7))
    dashboard = Dashboard(project, gh)
    dashboard.refresh()
    gh.answer(_row(7, "CLOSED"))

    dashboard.clock.now += 59.9
    dashboard.refresh()

    assert gh.lists == 1
    assert dashboard.pull_request() == (7, f"{URL}7", "open")

    dashboard.clock.now += 0.1
    dashboard.refresh()

    assert gh.lists == 2
    assert dashboard.pull_request() == (7, f"{URL}7", "closed")


def test_requests_queue_one_refresh_and_never_run_gh_themselves(project: Project) -> None:
    gh = FakeGh(_row(7))
    dashboard = Dashboard(project, gh)

    dashboard.token()
    assert dashboard.pull_request() is None
    assert dashboard.client.get("/api/hub").status_code == 200

    assert gh.calls == []
    assert len(dashboard.background.pending) == 1


def test_a_state_change_changes_the_token_and_rebuilds_every_cached_view(
    project: Project,
) -> None:
    _start(project)
    _landing(project, 7)
    gh = FakeGh(_row(7))
    dashboard = Dashboard(project, gh)
    dashboard.refresh()
    opened = dashboard.token()
    assert dashboard.snapshot().token == opened
    assert dashboard.hub().current == dashboard.phase().current == "plan"

    gh.answer(_row(7, "MERGED"))
    dashboard.clock.now += 60
    dashboard.refresh()
    merged = dashboard.token()

    assert merged != opened
    assert dashboard.snapshot().token == merged
    assert dashboard.hub().current == dashboard.phase().current == "close"

    dashboard.clock.now += 60
    dashboard.refresh()

    assert dashboard.token() == merged


def test_a_request_does_not_wait_for_gh_and_the_refresh_thread_is_a_daemon(
    project: Project,
) -> None:
    entered, release = threading.Event(), threading.Event()
    refreshers: list[threading.Thread] = []

    def blocked(*_args: object, **_kwargs: object) -> NoReturn:
        refreshers.append(threading.current_thread())
        entered.set()
        release.wait(10)
        raise FileNotFoundError("gh")

    cache = PullRequestCache(project.project_root, run=blocked)
    client = TestClient(create_app(project, cache.current))
    try:
        assert client.get("/api/snapshot").status_code == 200
        assert entered.wait(10)
        assert client.get("/api/token").status_code == 200
        assert [thread.daemon for thread in refreshers] == [True]
    finally:
        release.set()
        for thread in refreshers:
            thread.join(10)
