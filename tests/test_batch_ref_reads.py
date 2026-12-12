from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar

import pytest

from orchestra.conductor.landing.landing import LandingPlace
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


def test_read_refs_outside_repository_reads_missing(tmp_path: Path) -> None:
    assert landing.read_refs(tmp_path, ["main"], strict=True) == {"main": None}


def test_refs_fingerprint_batches_per_repository_and_matches_per_ref_reader(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, counting: type[CountingGit]
) -> None:
    first = _repo(tmp_path / "one")
    second = _repo(tmp_path / "two")
    places = {
        "a": LandingPlace(first, first, "work", "main"),
        "b": LandingPlace(first, first, "gone", "origin/main"),
        "c": LandingPlace(second, second, "work", "main"),
    }
    records = {name: {"subject": name, "lifecycle_state": "in_progress"} for name in places}
    monkeypatch.setattr(stages, "current_phases", lambda _records: records)
    monkeypatch.setattr(stages, "read_phase", lambda record: record["subject"])
    monkeypatch.setattr(stages, "phase_place", lambda name, _root: places[name])
    target = SimpleNamespace(project_root=tmp_path)

    batched = stages.refs_fingerprint(target, [])  # pyright: ignore[reportArgumentType]
    assert counting.subcommands == ["for-each-ref", "for-each-ref"]
    per_ref = stages.refs_fingerprint(target, [], _per_ref)  # pyright: ignore[reportArgumentType]
    assert batched == per_ref
    assert "missing" in batched
