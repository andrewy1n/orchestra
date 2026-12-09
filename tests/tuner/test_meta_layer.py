from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.canon.types import JsonObject
from orchestra.tools import Git
from orchestra.tools.errors import ToolError
from orchestra.tuner.meta.diff import ChangedFile, added_lines, changed_files, hunks
from orchestra.tuner.meta.output import dump_json, envelope, outcome, render
from orchestra.tuner.meta.worktree import base_worktree, detached_worktree
from orchestra.tuner.plugins.api import PluginContext

BASE_APP = "def add(a, b):\n    return a - b\n\n\nLIMIT = 1\n"
HEAD_APP = "def add(a, b):\n    return a + b\n\n\nLIMIT = 2\n\n\ndef extra():\n    return 5\n"


def _git(root: Path, *args: str) -> str:
    result = Git(root).run("-c", "user.name=meta", "-c", "user.email=meta@example.com", *args)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def _commit(root: Path, message: str) -> None:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", message)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "app.py").write_text(BASE_APP, encoding="utf-8")
    (root / "README.md").write_text("one\ntwo\n", encoding="utf-8")
    _commit(root, "base")
    _git(root, "checkout", "-q", "-b", "feature")
    (root / "app.py").write_text(HEAD_APP, encoding="utf-8")
    (root / "README.md").unlink()
    (root / "new_mod.py").write_text("VALUE = 1\nOTHER = 2\n", encoding="utf-8")
    _commit(root, "feature")
    _git(root, "checkout", "-q", "main")
    (root / "main_only.txt").write_text("later\n", encoding="utf-8")
    _commit(root, "main moves on")
    _git(root, "checkout", "-q", "feature")
    return root


def test_changed_files_lists_branch_changes_and_ignores_base_advances(repo: Path) -> None:
    assert changed_files(repo, "main", "HEAD") == (
        ChangedFile("README.md", "D"),
        ChangedFile("app.py", "M"),
        ChangedFile("new_mod.py", "A"),
    )


def test_added_lines_carry_head_line_numbers(repo: Path) -> None:
    found = [(line.path, line.line, line.text) for line in added_lines(repo, "main", "HEAD")]
    assert found == [
        ("app.py", 2, "    return a + b"),
        ("app.py", 5, "LIMIT = 2"),
        ("app.py", 6, ""),
        ("app.py", 7, ""),
        ("app.py", 8, "def extra():"),
        ("app.py", 9, "    return 5"),
        ("new_mod.py", 1, "VALUE = 1"),
        ("new_mod.py", 2, "OTHER = 2"),
    ]


def test_hunks_report_ranges_and_removed_lines(repo: Path) -> None:
    by_path = {(hunk.path, hunk.new_start): hunk for hunk in hunks(repo, "main", "HEAD")}
    swap = by_path[("app.py", 2)]
    assert (swap.old_start, swap.old_count, swap.new_count) == (2, 1, 1)
    assert swap.removed == ("    return a - b",)
    deleted = by_path[("README.md", 0)]
    assert deleted.new_count == 0
    assert deleted.removed == ("one", "two")
    assert by_path[("new_mod.py", 1)].new_count == 2


def test_hunks_restrict_to_requested_paths(repo: Path) -> None:
    assert {hunk.path for hunk in hunks(repo, "main", "HEAD", ["new_mod.py"])} == {"new_mod.py"}


def test_hunk_patch_reverse_applies_on_head(repo: Path) -> None:
    swap = next(hunk for hunk in hunks(repo, "main", "HEAD") if hunk.path == "app.py")
    check = Git(repo).run("apply", "-R", "--unidiff-zero", "--check", input=swap.patch)
    assert check.returncode == 0, check.stderr


def test_changed_files_raise_for_unknown_revision(repo: Path) -> None:
    with pytest.raises(ToolError, match=r"git diff .* failed"):
        changed_files(repo, "no-such-ref", "HEAD")


def test_base_worktree_checks_out_the_merge_base_and_cleans_up(repo: Path) -> None:
    with base_worktree(repo, "main") as path:
        assert (path / "app.py").read_text(encoding="utf-8") == BASE_APP
        assert (path / "README.md").exists()
        assert not (path / "main_only.txt").exists()
        assert str(path) in _git(repo, "worktree", "list")
    assert not path.exists()
    assert str(path) not in _git(repo, "worktree", "list")


def test_detached_worktree_is_removed_when_the_body_raises(repo: Path) -> None:
    seen: list[Path] = []
    with pytest.raises(RuntimeError, match="boom"), detached_worktree(repo, "main") as path:
        seen.append(path)
        raise RuntimeError("boom")
    assert not seen[0].exists()
    assert str(seen[0]) not in _git(repo, "worktree", "list")


def test_detached_worktree_rejects_unknown_revision(repo: Path) -> None:
    with (
        pytest.raises(ToolError, match=r"git worktree add .* failed"),
        detached_worktree(repo, "nope"),
    ):
        pass


def _context() -> PluginContext:
    return PluginContext(
        root=Path("."),
        stage="phase",
        revision="abc",
        kind="repair",
        domain="guard-security",
        base_revision="origin/main",
        phase_head="abc",
    )


def test_envelope_carries_the_calibrated_context() -> None:
    payload: JsonObject = {"items": ["a"]}
    result = envelope("meta-x", _context(), "one item", payload)
    assert result == {
        "plugin": "meta-x",
        "kind": "repair",
        "domain": "guard-security",
        "base": "origin/main",
        "head": "abc",
        "items": ["a"],
        "summary": "one item",
    }


def test_outcome_wraps_the_envelope_in_a_technique_result() -> None:
    result = outcome("skip", "meta-x", _context(), "no test diff")
    assert result.verdict == "skip"
    assert result.output["summary"] == "no test diff"


def test_render_caps_each_section_and_points_to_the_body() -> None:
    output = envelope("meta-x", _context(), "5 hits", {"hits": [f"file{n}.py:1" for n in range(5)]})
    text = render(output, limit=2)
    assert text.splitlines() == [
        "meta-x: 5 hits",
        "hits (5):",
        "- file0.py:1",
        "- file1.py:1",
        "- ... 3 more in the check-run body",
    ]


def test_dump_json_is_sorted_and_loads_back() -> None:
    output = envelope("meta-x", _context(), "s", {"hits": [{"b": 1, "a": 2}]})
    text = dump_json(output)
    assert text.index('"a"') < text.index('"b"')
    assert text.index('"base"') < text.index('"summary"')
