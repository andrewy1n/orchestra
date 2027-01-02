from __future__ import annotations

import io
import json
from collections.abc import Callable
from dataclasses import replace
from importlib import import_module
from pathlib import Path
from typing import NoReturn, ParamSpec, TypeVar

import pytest
from deliver_run_support import Call, FakeClock, FakeRunner, failed
from deliver_support import EFFORT, LANDING, PHASE, PHASE_BODY, git, make_world

from orchestra.canon.errors import StoreLockError
from orchestra.canon.project import Project
from orchestra.canon.workspace import Workspace, data_dir
from orchestra.conductor.agents import AgentResult
from orchestra.conductor.agents.telemetry import read_run_times
from orchestra.conductor.landing.merge_evidence import POST_MERGE_BASIS, EvidenceError
from orchestra.score.planning.blueprint import current_blueprint_record
from orchestra.stage import deliver, plan_write
from orchestra.stage.deliver import milestone
from orchestra.stage.deliver.routing import NO_FLAGS
from orchestra.stage.ingest import Ingested
from orchestra.tools.github import GitHubPullRequestDetails, GitHubRun
from orchestra.tuner.selection.coverage_map import MAP_FILENAME, SCHEMA_VERSION
from orchestra.views.cli import architecture_context, render_brief
from tests.deliver.test_merge_loop_ci import MILESTONE, MILESTONE_CONFIG, Pull, behave, evidence
from tests.deliver.test_milestone_base import advance
from tests.deliver.test_milestone_sync import SyncPull
from tests.stage.test_plan_write import AGENTS, PASS, reply

SLUG = "launch"
SECOND = "second"


def world(
    tmp_path: Path, *, second: bool = False, config: str = "", land: str = MILESTONE_CONFIG
) -> tuple[Project, Path, Path]:
    project, repo = make_world(
        tmp_path,
        blueprint=False,
        items={},
        config=land.replace(
            "[ci.workflows]", '[ci.workflows]\nschedule = ".github/workflows/schedule.yml"'
        )
        + AGENTS
        + '\n[verify.test-impacted]\nbase = "main"\nmax_map_age_days = 14\nbatches = [["tests/old"]]\n'
        + config,
    )
    project.create(
        record_type="score:milestone",
        subject=SLUG,
        payload={"title": "Launch", "ordinal": 1, "effort": EFFORT},
        body="## Goal\n\nShip two phases.\n\n## Exit criteria\n\n- It ships.\n- More work.\n",
    )
    phase = project.resolve("score:phase", PHASE)
    project.supersede(
        phase["id"],
        payload={**phase["payload"], "milestone": SLUG},
        body=f"{PHASE_BODY}\n\n## Requires\n\nnone\n\n## Provides\n\nnone\n\n{LANDING}",
    )
    if second:
        project.create(
            record_type="score:phase",
            subject=SECOND,
            payload={"title": "Second", "ordinal": 2, "effort": EFFORT, "milestone": SLUG},
            body=f"{PHASE_BODY}\n\n## Requires\n\nnone\n\n## Provides\n\nnone\n\n{LANDING.replace('phase/ph', 'phase/second')}",
        )
    (repo / "module.py").write_text("pass\n")
    test = repo / "tests/old/test_module.py"
    test.parent.mkdir(parents=True)
    test.write_text("pass\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "Add implementation")
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "push", "-q", "origin", "main")
    (data_dir(project) / MAP_FILENAME).write_text(
        json.dumps(
            {
                "schema_version": SCHEMA_VERSION,
                "commit": git(repo, "rev-parse", "main"),
                "entries": {"module.py": ["tests/old/test_module.py"]},
            }
        )
    )
    return project, repo, origin


class MilestonePulls(Pull):
    def __init__(self, repo: Path, origin: Path) -> None:
        super().__init__(repo)
        self.origin = origin
        self.pulls: dict[str, Pull] = {}
        self.commits: dict[int, str] = {}
        self.merge_bases: list[str] = []

    def _pull(self, number: int) -> Pull:
        return list(self.pulls.values())[number - 1]

    def find_pull_request(self, head: str) -> tuple[int, str] | None:
        if head not in self.pulls:
            return None
        number = list(self.pulls).index(head) + 1
        return number, f"https://github.com/o/r/pull/{number}"

    def push_branch(self, remote: str, branch: str) -> None:
        self.head = git(self.repo, "rev-parse", branch)
        git(self.repo, "push", "-q", "--force", remote, branch)
        if branch in self.pulls:
            self.pulls[branch].head = self.head

    def create_pull_request(
        self,
        head: str,
        base: str,
        title: str,
        body: str,
        *,
        draft: bool = False,
    ) -> tuple[int, str]:
        assert head not in self.pulls
        pull = Pull(self.repo)
        pull.remote = self.origin
        pull.base_branch = base
        pull.head = git(self.origin, "rev-parse", head)
        pull.create_pull_request(head, base, title, body, draft=draft)
        self.pulls[head] = pull
        found = self.find_pull_request(head)
        assert found is not None
        return found

    def update_pull_request(self, number: int, title: str, body: str) -> None:
        self._pull(number).update_pull_request(number, title, body)

    def pull_request_body(self, number: int) -> str:
        return self._pull(number).body

    def pull_request_is_draft(self, number: int) -> bool:
        return self._pull(number).draft

    def set_pull_request_draft(self, number: int, *, draft: bool) -> None:
        self._pull(number).draft = draft

    def head_sha(self, number: int) -> str:
        return self._pull(number).head

    def pull_request_details(self, number: int) -> GitHubPullRequestDetails:
        return replace(
            self._pull(number).pull_request_details(number),
            url=f"https://github.com/o/r/pull/{number}",
        )

    def squash_merge(self, number: int, expected_head: str) -> None:
        pull = self._pull(number)
        assert not pull.merged
        self.merge_bases.append(pull.base_branch)
        assert pull.base_branch == MILESTONE
        pull.squash_merge(number, expected_head)
        self.commits[number] = pull.base_tip()

    def pull_request_state(self, number: int) -> tuple[str, str]:
        pull = self._pull(number)
        return ("MERGED" if pull.merged else "OPEN"), pull.head

    def merge_commit_sha(self, number: int) -> str:
        return self.commits[number]

    def workflow_runs(self, workflow: str, commit: str) -> tuple[GitHubRun, ...]:
        assert workflow == "post-merge.yml"
        assert commit in self.commits.values()
        return (GitHubRun(42, "completed", self.conclusion),)


def runner() -> FakeRunner:
    planned = 0

    def answer(call: Call) -> str | None:
        nonlocal planned
        if call.role == "plan":
            planned += 1
            return reply().replace('"slug": "task"', f'"slug": "task-{planned}"')
        if call.role == "review" and call.cwd.name == "tree":
            return PASS
        if call.role == "outcome":
            response = behave(call)
            assert response is not None
            return response.replace(
                "### Met exit criteria\n\n- none", "### Met exit criteria\n\n- It ships."
            ).replace(
                "### Deviations\n\n- none", "### Deviations\n\n- [scope] Recorded adjustment."
            )

        if call.role == "build":
            for root in call.tasks.values():
                (root / "module.py").write_text(f"result = {planned}\n")
            return None
        return behave(call)

    return FakeRunner(answer)


def drive(repo: Path, client: MilestonePulls, adapter: FakeRunner) -> milestone.MilestoneResult:
    clock = FakeClock()
    return milestone.run(
        Workspace(repo),
        repo,
        SLUG,
        cwd=repo,
        stream=io.StringIO(),
        render_brief=render_brief,
        architecture_context=architecture_context,
        adapter_for=lambda spec: adapter,
        client_for=lambda root: client,
        clock=clock.time,
        sleep=clock.sleep,
        flags=NO_FLAGS,
    )


def install_evidence(monkeypatch: pytest.MonkeyPatch, client: MilestonePulls) -> None:
    monkeypatch.setattr(
        "orchestra.stage.deliver.merge_loop.collect_evidence",
        lambda root, url, config: evidence(client.head_sha(int(url.rsplit("/", 1)[1])), "pass"),
    )
    monkeypatch.setattr(
        "orchestra.stage.deliver.merge_loop.ingest_results", lambda *args: Ingested([], [])
    )


@pytest.mark.parametrize("remote_exists", [False, True])
def test_setup_uses_origin_main_and_edits_only_base(tmp_path: Path, remote_exists: bool) -> None:
    project, repo, origin = world(tmp_path)
    before = project.resolve("score:phase", PHASE)
    tip = advance(origin, "main", "remote work")
    if remote_exists:
        git(origin, "branch", MILESTONE, tip)
    milestone._setup(Workspace(repo), repo, SLUG, MILESTONE)
    after = project.resolve("score:phase", PHASE)
    assert before["id"] != after["id"]
    assert after.get("body") == (before.get("body") or "").replace(
        "base: main", f"base: {MILESTONE}"
    )
    assert git(repo, "rev-parse", "main") != tip
    assert git(repo, "rev-parse", MILESTONE) == git(origin, "rev-parse", MILESTONE) == tip
    milestone._setup(Workspace(repo), repo, SLUG, MILESTONE)
    assert project.resolve("score:phase", PHASE) == after


def test_setup_refuses_phase_with_progress_on_another_base(tmp_path: Path) -> None:
    project, repo, origin = world(tmp_path)
    git(repo, "branch", "phase/ph", "main")
    before = project.resolve("score:phase", PHASE)
    result = drive(repo, MilestonePulls(repo, origin), runner())
    assert (result.reason, result.phase) == ("base-mismatch", PHASE)
    assert project.resolve("score:phase", PHASE) == before


class Cut(BaseException):
    pass


_P = ParamSpec("_P")
_T = TypeVar("_T")


def cut_after(action: Callable[_P, _T]) -> Callable[_P, NoReturn]:
    def run(*args: _P.args, **kwargs: _P.kwargs) -> NoReturn:
        action(*args, **kwargs)
        raise Cut

    return run


@pytest.mark.parametrize(
    "cut",
    [
        "none",
        "setup",
        "sync",
        "plan-job",
        "plan",
        "build",
        "merge",
        "close",
        "post-merge",
        "final",
    ],
)
def test_two_phases_resume_and_publish_once(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cut: str,
) -> None:
    project, repo, origin = world(
        tmp_path,
        second=True,
        config='\n[verification.trust_surface]\npaths = ["module.py"]\n',
    )
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    adapter = runner()
    if cut != "none":
        with monkeypatch.context() as patch:
            if cut == "setup":
                patch.setattr(
                    milestone,
                    "update_milestone_branch",
                    cut_after(milestone.update_milestone_branch),
                )
            elif cut == "sync":
                patch.setattr(milestone, "sync_main", cut_after(milestone.sync_main))
            elif cut == "plan":
                patch.setattr(plan_write, "run", cut_after(plan_write.run))
            elif cut in {"plan-job", "build"}:
                behave_normally = adapter.behave

                def interrupt_job(call: Call) -> str | None:
                    if call.role == ("plan" if cut == "plan-job" else "build"):
                        raise Cut
                    answer = behave_normally(call)
                    assert answer is None or isinstance(answer, str)
                    return answer

                patch.setattr(adapter, "behave", interrupt_job)
            elif cut == "merge":
                patch.setattr(client, "squash_merge", cut_after(client.squash_merge))
            elif cut == "close":
                merge = import_module("orchestra.stage.deliver.merge_loop")
                patch.setattr(merge, "close_phase", cut_after(merge.close_phase))
            elif cut == "post-merge":

                def interrupted_ingest(*args: object) -> None:
                    raise Cut

                patch.setattr(
                    "orchestra.stage.deliver.merge_loop.ingest_results", interrupted_ingest
                )
            else:
                create = client.create_pull_request

                def create_then_cut(
                    head: str,
                    base: str,
                    title: str,
                    body: str,
                    *,
                    draft: bool = False,
                ) -> tuple[int, str]:
                    result = create(head, base, title, body, draft=draft)
                    if base == "main":
                        raise Cut
                    return result

                patch.setattr(client, "create_pull_request", create_then_cut)
            with pytest.raises(Cut):
                early = drive(repo, client, adapter)
                pytest.fail(str(early))

    if cut == "final":
        final = client.pulls[MILESTONE]
        final.draft = True
        with (repo / "orchestra.toml").open("a") as config:
            config.write("""
[checks.capture]
kind = "dynamic"
command = "false"
scope = ["module.py"]

[review.visual]
check = "capture"
output_dir = ".suite/capture"
dashboard_url = "http://localhost:8765"
""")
        git(repo, "add", "orchestra.toml")
        git(repo, "commit", "-qm", "Update visual scope")
        git(repo, "push", "-q", "origin", "main")
    result = drive(repo, client, adapter)
    assert result.result == "ready", result
    assert result.url == "https://github.com/o/r/pull/3"
    assert client.merge_bases == [MILESTONE, MILESTONE]
    assert len(client.pulls) == 3
    assert adapter.roles().count("plan") == (3 if cut == "plan-job" else 2)
    records = project.records()
    assert current_blueprint_record(records, PHASE) is not None
    assert current_blueprint_record(records, SECOND) is not None
    assert sum(record["record_type"] == "score:blueprint" for record in records) == 2
    second = repo / ".git/orchestra/plan-write" / SECOND / "report.json"
    assert json.loads(second.read_text())["revision"] == client.commits[1]
    final = client.pulls[MILESTONE]
    assert final.base_branch == "main"
    assert not final.draft
    assert all(sha in final.body for sha in client.commits.values())
    assert f"- {PHASE} · `module.py`" in final.body
    assert f"- {PHASE} · [scope] Recorded adjustment." in final.body
    if cut == "final":
        assert f"## UI changes\n\n- {PHASE} · `module.py`" in final.body
    assert "- [x] It ships." in final.body
    assert "- [ ] More work." in final.body


@pytest.mark.parametrize(
    ("error", "reason", "calls"),
    [
        (RuntimeError("oops"), "crash-limit", 2),
        (StoreLockError("locked"), "store-failure", 1),
    ],
)
def test_step_failure_limit(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    error: Exception,
    reason: str,
    calls: int,
) -> None:
    _, repo, origin = world(tmp_path)
    tries = 0

    def fail(*args: object) -> None:
        nonlocal tries
        tries += 1
        raise error

    monkeypatch.setattr(milestone, "_setup", fail)
    result = drive(repo, MilestonePulls(repo, origin), runner())
    assert result.reason == reason
    assert tries == calls
    assert milestone.state(milestone.directory(repo, SLUG)) == {"restarts": 0}


def test_invalid_check_routing_stops_a_phase_as_phase_failed(tmp_path: Path) -> None:
    _, repo, origin = world(tmp_path)
    (repo / "orchestra.local.toml").write_text(
        '[verification.routing]\npolicy = "random"\n', encoding="utf-8"
    )
    result = drive(repo, MilestonePulls(repo, origin), runner())
    assert result.result == "stopped"
    assert result.reason == "phase-failed"
    assert "verification.routing.policy" in result.detail
    assert milestone.state(milestone.directory(repo, SLUG)) == {"restarts": 0}


@pytest.mark.parametrize(("changes", "result"), [(1, "ready"), (3, "stopped")])
def test_changed_planning_inputs_plan_again_within_a_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, changes: int, result: str
) -> None:
    project, repo, origin = world(tmp_path)
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    adapter = runner()
    normal = adapter.behave
    made: list[str] = []

    def answer(call: Call) -> str | AgentResult | None:
        if call.role == "plan" and len(made) < changes:
            made.append(f"part-{len(made)}")
            project.create(
                record_type="composer:component",
                subject=made[-1],
                payload={"area": "general"},
                body="## Responsibility\n\nCatalog",
            )
        return normal(call)

    adapter.behave = answer
    outcome = drive(repo, client, adapter)
    assert outcome.result == result, outcome
    assert len(made) == changes
    assert adapter.roles().count("plan") == min(changes + 1, 3)
    if result == "stopped":
        assert outcome.reason == "plan-records-changed"


def test_a_kept_shape_warning_does_not_stop_a_milestone_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, origin = world(tmp_path)
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    adapter = runner()
    normal = adapter.behave

    def answer(call: Call) -> str | AgentResult | None:
        result = normal(call)
        if call.role == "plan" and isinstance(result, str):
            return result.replace(
                "### Local decisions\n\n- none",
                "### Local decisions\n\n- Keep `shape-missing`: the next phase adds shape",
            )
        return result

    adapter.behave = answer
    outcome = drive(repo, client, adapter)

    assert outcome.result == "ready", outcome
    report = json.loads(
        (repo / ".git" / "orchestra" / "plan-write" / PHASE / "report.json").read_text()
    )
    assert report["result"] == "planned"
    warning = next(row for row in report["shape_warnings"] if row["id"] == "shape-missing")
    assert warning["reason"] == "the next phase adds shape"
    assert adapter.roles().count("plan") == 1
    assert len(read_run_times(repo, PHASE)) >= 1


@pytest.mark.parametrize(
    ("kind", "reason"),
    [
        ("unsettled", "plan-refused"),
        ("plan", "plan-job-failed"),
        ("ci", "phase-failed"),
        ("human", "needs-human"),
        ("no-adapter", "needs-human"),
        ("deviation", "contract-deviation"),
        ("migration", "migration"),
    ],
)
def test_stops_before_planning_the_second_phase(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
    reason: str,
) -> None:
    land = MILESTONE_CONFIG
    if kind == "human":
        land = land.replace('milestone = "auto"', 'milestone = "human"')
    if kind == "no-adapter":
        land = land.replace('[merge_evidence]\nadapter = "github-actions"\n', "")
    project, repo, origin = world(tmp_path, second=True, land=land)
    client = MilestonePulls(repo, origin)
    install_evidence(monkeypatch, client)
    if kind == "ci":

        def refused(*args: object) -> NoReturn:
            raise EvidenceError("required checks are unavailable")

        monkeypatch.setattr("orchestra.stage.deliver.merge_loop.collect_evidence", refused)
    if kind == "migration":
        directory = repo / "orchestra/test/schemas"
        directory.mkdir(parents=True)
        (directory / "existing.json").write_text("{}\n")
        git(repo, "add", "orchestra")
        git(repo, "commit", "-qm", "Add schema directory")
        git(repo, "push", "-q", "origin", "main")
    adapter = runner()
    normal = adapter.behave

    def answer(call: Call) -> str | AgentResult | None:
        if kind == "plan" and call.role == "plan":
            return failed("plan failed")
        response = normal(call)
        if kind == "migration":
            path = "orchestra/test/schemas/test.json"
            if call.role == "plan":
                assert isinstance(response, str)
                return response.replace(
                    "- edit `module.py`", f"- new `{path}`\n- edit `module.py`"
                ).replace('"touches": ["module.py"', f'"touches": ["{path}", "module.py"')
            if call.role == "build":
                for root in call.tasks.values():
                    file = root / path
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_text("{}\n")
        return response

    adapter.behave = answer
    if kind == "unsettled":
        first = project.resolve("score:phase", PHASE)
        project.update(first["id"], transition="in_progress")
    if kind in {"deviation", "migration"}:
        pull_body = client.pull_request_body
        monkeypatch.setattr(
            client,
            "pull_request_body",
            lambda number: pull_body(number) + "\n## Contract Deviations\n\n- Contract changed.\n",
        )
    result = drive(repo, client, adapter)
    assert (result.result, result.reason, result.phase) == ("stopped", reason, PHASE), result
    if kind == "no-adapter":
        assert result.detail == "no merge evidence adapter"
    if kind == "human":
        assert "human-policy" in result.detail
    if kind == "migration":
        assert "migration:" in result.detail and "contract-deviation:" in result.detail
    assert current_blueprint_record(project.records(), SECOND) is None
    assert MILESTONE not in client.pulls


@pytest.mark.parametrize("unrelated", [False, True])
def test_post_merge_finding_blocks_all_next_work(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    unrelated: bool,
) -> None:
    project, repo, origin = world(tmp_path, second=True)
    client = MilestonePulls(repo, origin)
    adapter = runner()
    install_evidence(monkeypatch, client)
    subject = PHASE
    if unrelated:
        subject = "unrelated"
        project.create(
            record_type="score:phase",
            subject=subject,
            payload={"effort": EFFORT, "ordinal": 3, "title": "Unrelated"},
            body=PHASE_BODY,
        )
        project.create(
            record_type="tuner:finding",
            subject=subject,
            payload={
                "phase": subject,
                "effort": EFFORT,
                "needs": "human",
                "basis": POST_MERGE_BASIS + "1",
                "claim": "Failed",
                "invalidated_when": "The rerun passes",
            },
            body="## Evidence\n\nFailed.\n\n## Consequence\n\nStops.\n\n## Follow-up\n\nFix it.",
        )
    else:
        client.conclusion = "failure"
        with monkeypatch.context() as patch:
            patch.setattr(deliver, "deliver", cut_after(deliver.deliver))
            with pytest.raises(Cut):
                drive(repo, client, adapter)
    result = drive(repo, client, adapter)
    assert (result.result, result.reason, result.phase) == (
        "stopped",
        "post-merge-failed",
        subject,
    ), result
    assert subject in result.detail
    assert adapter.roles().count("plan") == (0 if unrelated else 1)
    assert MILESTONE not in client.pulls


def test_sync_failure_stops_before_planning(tmp_path: Path) -> None:
    _, repo, origin = world(tmp_path)
    git(origin, "branch", MILESTONE, "main")
    main = advance(origin, "main", "advance main")
    client = SyncPull(repo, origin)
    client.seed(f"sync/{SLUG}-{main[:12]}", "CLOSED", head_sha=main)
    adapter = runner()
    fake_clock = FakeClock()
    result = milestone.run(
        Workspace(repo),
        repo,
        SLUG,
        cwd=repo,
        stream=io.StringIO(),
        render_brief=render_brief,
        architecture_context=architecture_context,
        adapter_for=lambda spec: adapter,
        client_for=lambda root: client,
        clock=fake_clock.time,
        sleep=fake_clock.sleep,
    )
    assert (result.result, result.reason, result.phase) == ("stopped", "sync-failed", PHASE), result
    assert adapter.calls == []
    assert client.merges == []


def test_stop_time_holds_a_written_plan_without_a_branch(tmp_path: Path) -> None:
    project, repo, origin = world(tmp_path)
    workspace = Workspace(repo)
    phase = project.resolve("score:phase", PHASE)
    project.supersede(
        phase["id"], body=phase.get("body", "").replace("base: main", f"base: {MILESTONE}")
    )
    git(repo, "push", "-q", "origin", f"main:refs/heads/{MILESTONE}")
    git(repo, "branch", MILESTONE, "main")
    adapter = runner()
    planned = plan_write.run(
        project,
        repo,
        PHASE,
        stream=io.StringIO(),
        adapter_for=lambda spec: adapter,
    )
    assert planned.result == "planned"
    plan_before = current_blueprint_record(project.records(), PHASE)
    client = MilestonePulls(repo, origin)
    outcome = milestone.run(
        workspace,
        repo,
        SLUG,
        cwd=repo,
        stream=io.StringIO(),
        render_brief=render_brief,
        architecture_context=architecture_context,
        adapter_for=lambda spec: adapter,
        client_for=lambda root: client,
        may_start_phase=lambda: False,
    )
    assert (outcome.reason, outcome.phase) == ("stop-time", PHASE)
    assert current_blueprint_record(project.records(), PHASE) == plan_before
    assert adapter.roles().count("plan") == 1
    assert not client.pulls
