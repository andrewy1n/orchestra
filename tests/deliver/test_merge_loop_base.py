from __future__ import annotations

from pathlib import Path

import pytest
from deliver_run_support import Call, FakeRunner
from deliver_support import git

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
