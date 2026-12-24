from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from canon_support import REPO
from test_wave_end import PHASE, _git, _land, _world

from orchestra.canon.project import Project
from orchestra.conductor.tasks import wave


def _conflict(tmp_path: Path) -> tuple[Project, Path, Path]:
    project, repo = _world(tmp_path, {"a": "true", "b": "true"})
    _land(project, repo, "a", "shared.txt", "from a\n")
    _land(project, repo, "b", "shared.txt", "from b\n")
    result = wave.end(project, repo, PHASE)
    assert result.conflict == "b"
    return project, repo, repo / ".worktrees" / PHASE


def _trials(repo: Path) -> list[Path]:
    return list((repo / ".worktrees").glob(f"{PHASE}--resolve-*"))


def _open_questions(project: Project) -> list[str]:
    return [
        str(record["payload"].get("scope"))
        for record in project.list("score:continuity-question")
        if record["lifecycle_state"] == "open"
    ]


def test_resolve_refuses_while_an_unmerged_path_remains(tmp_path: Path) -> None:
    project, repo, _tree = _conflict(tmp_path)
    result = wave.resolve(project, repo, PHASE, "b")
    assert not result.ready
    assert any("unmerged" in reason and "shared.txt" in reason for reason in result.refusals)


def test_resolve_refuses_while_a_conflict_marker_remains(tmp_path: Path) -> None:
    project, repo, tree = _conflict(tmp_path)
    _git(tree, "add", "shared.txt")
    result = wave.resolve(project, repo, PHASE, "b")
    assert not result.ready
    assert not any("unmerged" in reason for reason in result.refusals)
    assert any("conflict marker" in reason and "shared.txt" in reason for reason in result.refusals)


def test_resolve_finds_a_conflict_marker_in_a_non_ascii_path(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "true", "b": "true"})
    _land(project, repo, "a", "café.txt", "from a\n")
    _land(project, repo, "b", "café.txt", "from b\n")
    assert wave.end(project, repo, PHASE).conflict == "b"
    tree = repo / ".worktrees" / PHASE
    unmerged = wave.resolve(project, repo, PHASE, "b")
    assert any("unmerged" in reason and "café.txt" in reason for reason in unmerged.refusals)
    _git(tree, "add", "café.txt")

    result = wave.resolve(project, repo, PHASE, "b")

    assert result.refusals == ("conflict marker remains in: café.txt",)


def test_resolve_runs_again_after_a_killed_run_left_its_trial_worktree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, repo, tree = _conflict(tmp_path)
    (tree / "shared.txt").write_text("from a\nfrom b\n")
    _git(tree, "add", "shared.txt")
    git_text = wave._git_text

    def killed(cwd: Path, *args: str) -> str:
        if args[:2] == ("worktree", "remove"):
            raise KeyboardInterrupt
        return git_text(cwd, *args)

    with monkeypatch.context() as patch:
        patch.setattr(wave, "_git_text", killed)
        with pytest.raises(KeyboardInterrupt):
            wave.resolve(project, repo, PHASE, "b")
    left = _trials(repo)
    assert len(left) == 1

    result = wave.resolve(project, repo, PHASE, "b")

    assert result.ready, result.refusals
    assert _trials(repo) == left


def test_resolve_marker_check_ignores_unchanged_files_that_hold_marker_text(
    tmp_path: Path,
) -> None:
    project, repo, tree = _conflict(tmp_path)
    (tree / "shared.txt").write_text("from a\nfrom b\n")
    _git(tree, "add", "shared.txt")
    result = wave.resolve(project, repo, PHASE, "b")
    assert result.ready, result.refusals


def test_resolve_commits_a_changed_schema_snapshot_and_no_other_store_file(
    tmp_path: Path,
) -> None:
    project, repo, tree = _conflict(tmp_path)
    (tree / "shared.txt").write_text("from a\nfrom b\n")
    _git(tree, "add", "shared.txt")
    (tree / ".canon" / "schemas").mkdir(parents=True, exist_ok=True)
    (tree / ".canon" / "schemas" / "new.json").write_text("{}\n")
    (tree / ".canon" / "extra.json").write_text("{}\n")
    result = wave.resolve(project, repo, PHASE, "b")
    assert result.ready, result.refusals
    committed = _git(tree, "ls-tree", "-r", "--name-only", "HEAD", "--", ".canon").splitlines()
    assert ".canon/schemas/new.json" in committed
    assert ".canon/extra.json" not in committed


def test_resolve_refused_leaves_the_question_open_and_writes_no_record(tmp_path: Path) -> None:
    project, repo, tree = _conflict(tmp_path)
    before = len(project.records())
    head = _git(tree, "rev-parse", "HEAD")
    result = wave.resolve(project, repo, PHASE, "b")
    assert not result.ready
    assert _open_questions(project) == []
    assert len(project.records()) == before
    assert _git(tree, "rev-parse", "HEAD") == head


def test_resolve_does_not_require_an_open_question(tmp_path: Path) -> None:
    project, repo = _world(tmp_path, {"a": "true"})
    before = len(project.records())
    try:
        result = wave.resolve(project, repo, PHASE, "a")
    except wave.WaveError as exc:
        assert "continuity" not in str(exc)
        assert project.list("score:continuity-question") == []
        return
    assert "merge:a" not in " ".join(result.refusals)
    assert _open_questions(project) == []
    assert len(project.records()) == before


def _grep_world(tmp_path: Path, extra: tuple[str, ...] = ()) -> tuple[Project, Path, Path]:
    commands = {"a": "grep -q 'from a' shared.txt", "b": "grep -q 'from b' shared.txt"}
    commands.update({slug: "true" for slug in extra})
    project, repo = _world(tmp_path, commands)
    _land(project, repo, "a", "shared.txt", "from a\n")
    _land(project, repo, "b", "shared.txt", "from b\n")
    for slug in extra:
        _land(project, repo, slug, f"{slug}.txt", f"{slug}\n")
    result = wave.end(project, repo, PHASE)
    assert result.conflict == "b"
    return project, repo, repo / ".worktrees" / PHASE


def _keep(tree: Path, text: str) -> None:
    (tree / "shared.txt").write_text(text)
    _git(tree, "add", "shared.txt")


def test_resolve_incoming_acceptance_must_pass_on_the_merge(tmp_path: Path) -> None:
    project, repo, tree = _grep_world(tmp_path)
    _keep(tree, "from a\n")
    before = {record["id"] for record in project.list("tuner:check-run")}
    result = wave.resolve(project, repo, PHASE, "b")
    assert result.ready, result.refusals
    assert _open_questions(project) == []
    assert {record["id"] for record in project.list("tuner:check-run")} == before


def test_resolve_merged_acceptance_must_pass_on_the_merge(tmp_path: Path) -> None:
    project, repo, tree = _grep_world(tmp_path)
    _keep(tree, "from b\n")
    before = {record["id"] for record in project.list("tuner:check-run")}
    result = wave.resolve(project, repo, PHASE, "b")
    assert result.ready, result.refusals
    assert _open_questions(project) == []
    assert {record["id"] for record in project.list("tuner:check-run")} == before


def test_resolve_commits_merge_with_both_parents(tmp_path: Path) -> None:
    project, repo, tree = _grep_world(tmp_path)
    before = _git(tree, "rev-parse", "HEAD")
    _keep(tree, "from a\nfrom b\n")
    result = wave.resolve(project, repo, PHASE, "b")
    assert result.ready, result.refusals
    head = _git(tree, "rev-parse", "HEAD")
    assert head == result.commit
    parents = _git(tree, "rev-list", "--parents", "-n", "1", "HEAD").split()[1:]
    assert parents[0] == before
    assert parents[1] == _git(repo, "rev-parse", f"task/{PHASE}/b")
    assert _git(tree, "status", "--porcelain") == ""
    assert not (Path(_git(tree, "rev-parse", "--git-dir")) / "MERGE_HEAD").exists()
    assert (tree / "shared.txt").read_text() == "from a\nfrom b\n"
    assert _trials(repo) == []


def test_resolve_records_check_runs_at_the_merge_commit(tmp_path: Path) -> None:
    project, repo, tree = _grep_world(tmp_path)
    _keep(tree, "from a\nfrom b\n")
    result = wave.resolve(project, repo, PHASE, "b")
    assert result.ready, result.refusals
    at_merge = {
        record["subject"]
        for record in project.list("tuner:check-run")
        if record["payload"].get("revision") == result.commit
    }
    assert at_merge == set()


def test_resolve_answers_question_for_the_merge(tmp_path: Path) -> None:
    project, repo, tree = _grep_world(tmp_path)
    _keep(tree, "from a\nfrom b\n")
    assert wave.resolve(project, repo, PHASE, "b").ready
    assert project.list("score:continuity-question") == []


def test_resolve_wave_end_continues_with_the_remaining_tasks(tmp_path: Path) -> None:
    project, repo, tree = _grep_world(tmp_path, extra=("c",))
    assert not (tree / "c.txt").exists()
    _keep(tree, "from a\nfrom b\n")
    assert wave.resolve(project, repo, PHASE, "b").ready
    result = wave.end(project, repo, PHASE)
    assert result.conflict == ""
    assert result.merged == ("c",)
    assert (tree / "c.txt").exists()


def test_resolve_cli_exits_one_and_names_the_reason_while_a_conflict_remains(
    tmp_path: Path,
) -> None:
    _project, repo, _tree = _conflict(tmp_path)
    env = dict(os.environ, PYTHONPATH=str(REPO))
    result = subprocess.run(
        [sys.executable, "-m", "orchestra.cli", "wave", "resolve", PHASE, "b"],
        capture_output=True,
        text=True,
        cwd=repo,
        env=env,
    )
    assert result.returncode == 1
    assert "shared.txt" in result.stderr
    payload = subprocess.run(
        [sys.executable, "-m", "orchestra.cli", "wave", "resolve", PHASE, "b", "--json"],
        capture_output=True,
        text=True,
        cwd=repo,
        env=env,
    )
    assert payload.returncode == 1
    assert json.loads(payload.stdout)["ready"] is False


def _cli(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, PYTHONPATH=str(REPO))
    return subprocess.run(
        [sys.executable, "-m", "orchestra.cli", "wave", *args],
        capture_output=True,
        text=True,
        cwd=repo,
        env=env,
    )


def test_end_to_end_wave_resolve(tmp_path: Path) -> None:
    project, repo = _world(
        tmp_path,
        {"a": "grep -q 'from a' shared.txt", "b": "grep -q 'from b' shared.txt"},
    )
    _land(project, repo, "a", "shared.txt", "from a\n")
    _land(project, repo, "b", "shared.txt", "from b\n")
    tree = repo / ".worktrees" / PHASE

    ended = _cli(repo, "end", PHASE)
    assert ended.returncode == 1
    assert _open_questions(project) == []

    refused = _cli(repo, "resolve", PHASE, "b")
    assert refused.returncode == 1
    assert "unmerged" in refused.stderr

    _keep_both(tree)
    resolved = _cli(repo, "resolve", PHASE, "b")
    assert resolved.returncode == 0, resolved.stderr
    assert _open_questions(project) == []
    assert _git(tree, "status", "--porcelain") == ""


def _keep_both(tree: Path) -> None:
    (tree / "shared.txt").write_text("from a\nfrom b\n")
    _git(tree, "add", "shared.txt")
