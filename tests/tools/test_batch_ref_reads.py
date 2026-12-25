from __future__ import annotations

import subprocess
from pathlib import Path
from typing import ClassVar

import pytest
from canon_support import make_project

from orchestra.canon.types import Record
from orchestra.tools import Git, GitResult
from orchestra.views.read import landing, stages


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True)
    return done.stdout.strip()


def _repo(path: Path) -> Path:
    path.mkdir()
    _git(path, "init", "-q", "-b", "main")
    _git(
        path,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@t",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "a",
    )
    _git(path, "branch", "work")
    _git(path, "update-ref", "refs/remotes/origin/main", "HEAD")
    return path


class CountingGit(Git):
    subcommands: ClassVar[list[str]] = []

    def run(self, *args: str, input: str | None = None) -> GitResult:
        CountingGit.subcommands.append(args[0])
        return super().run(*args, input=input)


@pytest.fixture
def counting(monkeypatch: pytest.MonkeyPatch) -> type[CountingGit]:
    CountingGit.subcommands = []
    monkeypatch.setattr(landing, "Git", CountingGit)
    return CountingGit


def _per_ref(root: Path, ref: str) -> str | None:
    return Git(root).find_ref(ref, outside_is_missing=True)


def test_read_refs_uses_one_for_each_ref_call_and_matches_rev_parse(
    tmp_path: Path, counting: type[CountingGit]
) -> None:
    root = _repo(tmp_path / "repo")
    refs = ["refs/heads/work", "main", "origin/main", "refs/heads/gone", "nope"]
    found = landing.read_refs(root, refs)
    assert counting.subcommands == ["for-each-ref"]
    assert found == {ref: _per_ref(root, ref) for ref in refs}
    assert found["refs/heads/gone"] is None
    assert found["main"] == _git(root, "rev-parse", "HEAD")


def test_read_refs_outside_repository_reads_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    assert landing.read_refs(tmp_path, ["main"], strict=True) == {"main": None}


@pytest.mark.parametrize("strict", [False, True])
def test_read_refs_in_an_absent_folder_reads_missing(tmp_path: Path, strict: bool) -> None:
    gone = tmp_path / "gone"
    assert landing.read_refs(gone, ["main", "refs/heads/work"], strict=strict) == {
        "main": None,
        "refs/heads/work": None,
    }


def test_refs_fingerprint_batches_per_repository_and_matches_per_ref_reader(
    tmp_path: Path, counting: type[CountingGit]
) -> None:
    first = _repo(tmp_path / "one")
    second = _repo(tmp_path / "two")
    target = make_project(tmp_path / "project")
    records: list[Record] = []
    for name, repo, branch, base in (
        ("a", first, "work", "main"),
        ("b", first, "gone", "origin/main"),
        ("c", second, "work", "main"),
    ):
        records.append(
            {
                "id": f"phase-{name}",
                "record_type": "score:phase",
                "subject": name,
                "lifecycle_state": "in_progress",
                "payload": {"title": name, "effort": "effort", "ordinal": 1},
                "revision": "",
                "recorded_at": "2026-01-01T00:00:00Z",
                "relationships": {},
                "body": f"## Landing\n\nRepo: {repo}\nBranch: {branch}\nBase: {base}\n",
            }
        )

    batched = stages.refs_fingerprint(target, records)
    assert counting.subcommands == ["for-each-ref", "for-each-ref"]
    assert batched == stages.refs_fingerprint(target, records, _per_ref)
    assert "missing" in batched


def test_refs_fingerprint_omits_a_phase_with_no_landing_section(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "repo")
    target = make_project(tmp_path / "project")
    bare: Record = {
        "id": "phase-bare",
        "record_type": "score:phase",
        "subject": "bare",
        "lifecycle_state": "in_progress",
        "payload": {"title": "bare", "effort": "effort", "ordinal": 1},
        "revision": "",
        "recorded_at": "2026-01-01T00:00:00Z",
        "relationships": {},
        "body": "## Problem\n\nNo landing.\n",
    }
    done: Record = {
        **bare,
        "id": "phase-done",
        "subject": "done",
        "lifecycle_state": "done",
        "body": "## Problem\n\nDone.\n",
    }
    placed: Record = {
        **bare,
        "id": "phase-placed",
        "subject": "placed",
        "body": f"## Landing\n\nRepo: {repo}\nBranch: work\nBase: main\n",
    }

    found = stages.refs_fingerprint(target, [bare, done, placed])

    assert "refs/heads/phase/bare" not in found
    assert "refs/heads/phase/done" not in found
    assert "refs/heads/work" in found
