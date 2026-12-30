from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest
from deliver_run_support import Call, FakeRunner
from deliver_support import PHASE, git

from orchestra.canon.project import Project
from orchestra.conductor.agents.telemetry import phase_deliver_dir
from orchestra.conductor.landing.merge_evidence import EvidenceSnapshot
from orchestra.conductor.landing.merge_request import write_merge_request
from orchestra.config.project_config import ProjectConfig
from orchestra.stage.deliver import log_directory
from orchestra.stage.deliver.prompts import base_job_name
from tests.deliver.test_merge_loop_ci import (
    CONFIG,
    MILESTONE,
    MILESTONE_CONFIG,
    behave,
    drive,
    evidence,
    evidence_source,
    milestone_repository,
    repository,
)


@pytest.mark.parametrize("mode", ["unrelated", "overlap", "resolve", "refuse"])
def test_base_updates_only_when_required(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    _, repo, pull = repository(tmp_path)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    original = drive(repo, pull, FakeRunner(behave))
    assert not original.blocked
    old_head = pull.head
    file = "other.txt" if mode == "unrelated" else "a.txt"
    (repo / file).write_text("a\n" if mode == "overlap" else "from main\n")
    git(repo, "add", file)
    git(repo, "commit", "-qm", "base change")
    pull.conflicting = mode in ("resolve", "refuse")

    def resolve(call: Call) -> str | None:
        if call.role != "resolve":
            return behave(call)
        assert "main" in call.prompt
        if mode == "refuse":
            return "BLOCKED main: contract-repo: cannot reconcile the changes"
        (call.cwd / "a.txt").write_text("a\nfrom main\n")
        return None

    runner = FakeRunner(resolve)
    delivered = drive(repo, pull, runner)
    assert delivered.blocked == (mode == "refuse")
    assert ("resolve" in runner.roles()) == (mode in ("resolve", "refuse"))
    tree = repo / ".worktrees" / "ph"
    assert not git(tree, "status", "--porcelain")
    if mode in ("unrelated", "refuse"):
        assert git(tree, "rev-parse", "HEAD") == pull.head == old_head
    else:
        assert git(tree, "rev-parse", "HEAD^2") == git(repo, "rev-parse", "main")
        assert pull.head != old_head


@pytest.mark.parametrize("mode", ["resolve", "refuse"])
def test_base_update_handles_a_slash_in_the_base_branch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    _, repo, pull = repository(tmp_path)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    original = drive(repo, pull, FakeRunner(behave))
    assert not original.blocked
    old_head = pull.head
    base = "release/1.0"
    job = base_job_name(base)
    git(repo, "checkout", "-b", base)
    (repo / "a.txt").write_text("from release\n")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-qm", "base change")
    git(repo, "checkout", "main")
    pull.base_branch = base
    pull.conflicting = True

    def resolve(call: Call) -> str | None:
        if call.role != "resolve":
            return behave(call)
        assert f"Resolve the merge of `{base}` into the phase branch" in call.prompt
        assert f"BLOCKED {job}:" in call.prompt
        if mode == "refuse":
            return f"BLOCKED {job}: contract-repo: cannot reconcile the changes"
        (call.cwd / "a.txt").write_text("a\nfrom release\n")
        return None

    runner = FakeRunner(resolve)
    delivered = drive(repo, pull, runner)
    assert delivered.blocked == (mode == "refuse")
    assert "resolve" in runner.roles()
    directory = phase_deliver_dir(repo, PHASE)
    starts = [
        row
        for row in (
            json.loads(line) for line in (directory / "jobs.jsonl").read_text().splitlines()
        )
        if row.get("event") == "start" and row.get("role") == "resolve"
    ]
    assert starts
    started = starts[-1]
    assert started["name"] == job
    prompt_file = started["prompt_file"]
    assert isinstance(prompt_file, str)
    assert "/" not in prompt_file
    prompt_text = (directory / prompt_file).read_text()
    assert f"`{base}`" in prompt_text
    tree = repo / ".worktrees" / "ph"
    assert not git(tree, "status", "--porcelain")
    if mode == "refuse":
        assert git(tree, "rev-parse", "HEAD") == pull.head == old_head
    else:
        assert git(tree, "rev-parse", "HEAD^2") == git(repo, "rev-parse", base)
        assert pull.head != old_head


def edit_in_phase(path: str, change: Callable[[str], str]) -> Callable[[Call], str | None]:
    def behave_and_edit(call: Call) -> str | None:
        result = behave(call)
        for root in call.tasks.values():
            (root / path).write_text(change((root / path).read_text()))
        return result

    return behave_and_edit


def reason_lines(project: Project) -> list[str]:
    decision = project.list("conductor:merge-decision")[-1]["payload"]
    assert isinstance(decision, dict)
    found = decision["reasons"]
    assert isinstance(found, list)
    return [str(reason) for reason in found]


def reasons(project: Project) -> list[str]:
    return [line.split(":")[0] for line in reason_lines(project)]


def decisions(project: Project) -> list[str]:
    return [
        str(record["payload"]["decision"]) for record in project.list("conductor:merge-decision")
    ]


@pytest.mark.parametrize("base", ["main", MILESTONE])
def test_a_phase_cannot_loosen_the_policy_in_its_own_pull_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, base: str
) -> None:
    if base == "main":
        project, repo, pull = repository(tmp_path)
        change = edit_in_phase(
            "orchestra.toml", lambda text: text.replace('merge = "human"', 'merge = "auto"')
        )
    else:
        config = CONFIG.replace('merge = "human"', 'merge = "human"\nmilestone = "human"')
        project, repo, pull = milestone_repository(tmp_path, config)
        change = edit_in_phase(
            "orchestra.toml", lambda text: text.replace('milestone = "human"', 'milestone = "auto"')
        )
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    delivered = drive(repo, pull, FakeRunner(change))
    assert not delivered.blocked
    assert decisions(project) == ["wait-for-human"]
    assert "human-policy" in reasons(project)
    assert pull.squashes == []


def test_a_phase_cannot_narrow_the_trust_surface_in_its_own_pull_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = CONFIG.replace('merge = "human"', 'merge = "auto"')
    project, repo, pull = repository(
        tmp_path, config + '\n[verification.trust_surface]\npaths = ["a.txt"]\n'
    )
    change = edit_in_phase(
        "orchestra.toml", lambda text: text.replace('paths = ["a.txt"]', 'paths = ["nothing/**"]')
    )
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    assert not drive(repo, pull, FakeRunner(change)).blocked
    assert decisions(project) == ["wait-for-human"]
    assert "trust-surface: a.txt" in reason_lines(project)
    assert pull.squashes == []


def test_the_evidence_adapter_comes_from_the_base_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, repo, pull = repository(tmp_path, CONFIG.replace('merge = "human"', 'merge = "auto"'))
    change = edit_in_phase(
        "orchestra.toml",
        lambda text: text.replace('adapter = "github-actions"', 'adapter = "other"'),
    )
    adapters: list[str | None] = []

    def collect(root: Path, url: str, config: ProjectConfig) -> EvidenceSnapshot:
        adapters.append(config.merge_evidence_adapter)
        return evidence(pull.head, "pass")

    monkeypatch.setattr("orchestra.stage.deliver.merge_loop.collect_evidence", collect)
    assert not drive(repo, pull, FakeRunner(change)).blocked
    assert adapters
    assert set(adapters) == {"github-actions"}


@pytest.mark.parametrize("requested", [False, True])
def test_a_base_without_an_evidence_adapter_leaves_the_pull_request_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, requested: bool
) -> None:
    project, repo, pull = repository(tmp_path)
    evidence_source(monkeypatch, pull, lambda head: evidence(head, "pass"))
    assert not drive(repo, pull, FakeRunner(behave)).blocked
    config = (repo / "orchestra.toml").read_text()
    (repo / "orchestra.toml").write_text(
        config.replace('[merge_evidence]\nadapter = "github-actions"\n', "")
    )
    git(repo, "commit", "-qam", "drop the adapter")
    if requested:
        write_merge_request(log_directory(repo, PHASE), pull.head)
    delivered = drive(repo, pull, FakeRunner(behave))
    assert "merge_evidence.adapter" in delivered.blocker
    assert pull.squashes == []
    assert project.resolve("score:phase", PHASE)["lifecycle_state"] == "in_progress"
    log = "\n".join(
        path.read_text(errors="replace")
        for path in phase_deliver_dir(repo, PHASE).rglob("*")
        if path.is_file()
    )
    assert "merge_evidence.adapter is missing at base commit" in log


def test_a_milestone_base_with_no_required_checks_blocks_the_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, pull = milestone_repository(tmp_path, MILESTONE_CONFIG)
    evidence_source(
        monkeypatch,
        pull,
        lambda head: EvidenceSnapshot(
            head, unresolved=f"no required CI checks are configured for {MILESTONE}"
        ),
    )
    delivered = drive(repo, pull, FakeRunner(behave))
    assert delivered.blocked
    assert "no required CI checks" in delivered.blocker
    assert decisions(project) == ["blocked"]
    assert reasons(project) == ["ci-unreadable"]
    assert pull.squashes == []
