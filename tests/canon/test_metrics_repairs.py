from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from canon_support import make_project, seed_effort

from orchestra.canon.project import Project
from orchestra.cli import main
from orchestra.metrics.instants import parse_instant
from orchestra.metrics.repairs import RepairRow, build_repair_rows


def _git(root: Path, *args: str, date: str | None = None) -> str:
    env = dict(os.environ)
    if date:
        env["GIT_AUTHOR_DATE"] = date
        env["GIT_COMMITTER_DATE"] = date
    result = subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    return result.stdout.strip()


def _commit(root: Path, subject: str, date: str) -> str:
    _git(root, "commit", "--allow-empty", "-q", "-m", subject, date=date)
    return _git(root, "rev-parse", "HEAD")


@pytest.fixture
def project(tmp_path: Path) -> Project:
    project = make_project(tmp_path)
    seed_effort(project)
    _git(tmp_path, "checkout", "-q", "-b", "main")
    _commit(tmp_path, "chore: start", "2026-10-01T00:00:00+00:00")
    return project


def _cli(root: Path, *extra: str) -> int:
    return main(["metrics", "repairs", "--since", "2026-10-26", *extra, str(root)])


def test_lists_each_fix_commit_without_a_repair_link(tmp_path: Path, project: Project) -> None:
    first = _commit(tmp_path, "fix: repair x", "2026-10-27T00:00:00+00:00")
    second = _commit(tmp_path, "fix(cli): repair y", "2026-10-28T00:00:00+00:00")
    _commit(tmp_path, "feat: not a fix", "2026-10-29T00:00:00+00:00")

    rows = {r.sha: r for r in build_repair_rows(tmp_path, since="2026-10-26")}

    assert project.list("conductor:repair-link") == []
    assert set(rows) == {first, second}
    assert isinstance(rows[first], RepairRow)
    assert rows[first].subject == "fix: repair x"
    assert (rows[first].cause, rows[first].phase) == (None, None)
    assert (rows[second].cause, rows[second].phase) == (None, None)


def test_cli_prints_each_unlinked_fix(
    tmp_path: Path, project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    linked = _commit(tmp_path, "fix: repair x", "2026-10-27T00:00:00+00:00")

    code = _cli(tmp_path)

    out = capsys.readouterr().out
    assert project.list("conductor:repair-link") == []
    assert code == 1
    assert linked in out
    assert "fix: repair x" in out
    assert "\t-\t-" in out


def test_exit_1_when_a_fix_commit_has_no_link(
    tmp_path: Path, project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    _commit(tmp_path, "fix: repair x", "2026-10-27T00:00:00+00:00")
    bare = _commit(tmp_path, "fix: repair z", "2026-10-28T00:00:00+00:00")

    code = _cli(tmp_path)

    out = capsys.readouterr().out
    assert project.list("conductor:repair-link") == []
    assert code == 1
    assert bare in out
    assert "fix: repair z" in out


def test_exit_1_when_fix_commits_cannot_be_linked(tmp_path: Path, project: Project) -> None:
    _commit(tmp_path, "fix: repair x", "2026-10-27T00:00:00+00:00")
    _commit(tmp_path, "fix: repair y", "2026-10-28T00:00:00+00:00")

    assert project.list("conductor:repair-link") == []
    assert _cli(tmp_path) == 1


def test_exit_0_when_no_fix_commit_is_in_the_window(tmp_path: Path, project: Project) -> None:
    _commit(tmp_path, "feat: add", "2026-10-27T00:00:00+00:00")

    assert _cli(tmp_path) == 0


def test_since_excludes_older_fix_commits(
    tmp_path: Path, project: Project, capsys: pytest.CaptureFixture[str]
) -> None:
    old = _commit(tmp_path, "fix: old repair", "2026-10-10T00:00:00+00:00")
    new = _commit(tmp_path, "fix: new repair", "2026-10-30T00:00:00+00:00")

    code = _cli(tmp_path)

    out = capsys.readouterr().out
    assert project.list("conductor:repair-link") == []
    assert code == 1
    assert old not in out
    assert new in out
    assert [r.sha for r in build_repair_rows(tmp_path, since="2026-10-26")] == [new]
    assert {r.sha for r in build_repair_rows(tmp_path, since="2026-10-01")} == {old, new}


def test_reads_main_not_the_checked_out_branch(tmp_path: Path, project: Project) -> None:
    on_main = _commit(tmp_path, "fix: on main", "2026-10-27T00:00:00+00:00")
    _git(tmp_path, "checkout", "-q", "-b", "side")
    _commit(tmp_path, "fix: on side", "2026-10-28T00:00:00+00:00")

    assert [r.sha for r in build_repair_rows(tmp_path, since="2026-10-26")] == [on_main]


def test_command_leaves_the_store_unchanged(tmp_path: Path, project: Project) -> None:
    _commit(tmp_path, "fix: repair x", "2026-10-27T00:00:00+00:00")
    before = len(project.records())

    _cli(tmp_path)

    assert len(project.records()) == before


def test_z_suffixed_timestamp_parses_as_utc() -> None:
    moment = parse_instant("2026-10-28T00:00:00Z")

    assert moment == parse_instant("2026-10-28T00:00:00+00:00")
    assert moment.utcoffset() is not None


def test_since_with_z_suffix_selects_fix_commits(tmp_path: Path, project: Project) -> None:
    kept = _commit(tmp_path, "fix: after", "2026-10-28T00:00:00+00:00")
    _commit(tmp_path, "fix: before", "2026-10-20T00:00:00+00:00")

    rows = build_repair_rows(tmp_path, since="2026-10-26T00:00:00Z")

    assert [r.sha for r in rows] == [kept]
