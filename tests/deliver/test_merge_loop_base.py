from __future__ import annotations

import json
from pathlib import Path

import pytest
from deliver_run_support import Call, FakeRunner
from deliver_support import PHASE, git

from orchestra.conductor.agents.telemetry import phase_deliver_dir
from orchestra.stage.deliver.prompts import base_job_name
from tests.deliver.test_merge_loop_ci import behave, drive, evidence, evidence_source, repository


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
