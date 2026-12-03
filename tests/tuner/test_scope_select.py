from __future__ import annotations

from orchestra.tuner.catalog import expand_files, paths_in_scope


def test_in_scope_nested_glob_matches_any_depth() -> None:
    paths = ["src/a.py", "src/pkg/b.py", "src/pkg/deep/c.py", "docs/d.py"]
    assert paths_in_scope(["src/**/*.py"], paths) == [
        "src/a.py",
        "src/pkg/b.py",
        "src/pkg/deep/c.py",
    ]


def test_in_scope_single_star_does_not_cross_slash() -> None:
    paths = ["src/a.py", "src/pkg/b.py"]
    assert paths_in_scope(["src/*.py"], paths) == ["src/a.py"]


def test_in_scope_exclude_removes_matches() -> None:
    paths = ["src/a.py", "src/tests/t.py", "src/pkg/b.py"]
    assert paths_in_scope(["src/**", ":!src/tests/**"], paths) == [
        "src/a.py",
        "src/pkg/b.py",
    ]


def test_in_scope_non_matching_paths_dropped() -> None:
    assert paths_in_scope(["src/**"], ["README.md", "docs/x.md"]) == []


def test_in_scope_empty_scope_returns_all_paths() -> None:
    paths = ["b.txt", "a/c.py", "z.md"]
    assert paths_in_scope([], paths) == paths


def test_in_scope_preserves_input_order() -> None:
    paths = ["src/z.py", "src/a.py", "src/m.py"]
    assert paths_in_scope(["src/*.py"], paths) == paths


def test_expand_files_replaces_placeholder() -> None:
    assert expand_files("ruff check {files}", ["a.py"]) == "ruff check a.py"


def test_expand_files_joins_multiple_paths() -> None:
    assert expand_files("lint {files}", ["a.py", "b/c.py"]) == "lint a.py b/c.py"


def test_expand_files_quotes_path_with_space() -> None:
    assert expand_files("lint {files}", ["my file.py", "b.py"]) == "lint 'my file.py' b.py"


def test_expand_files_without_placeholder_unchanged() -> None:
    assert expand_files("make test", ["a.py"]) == "make test"


PLAIN_DIRECTORY_PATHS = ["src/a.py", "src/sub/b.py", "srcx/c.py", "other/d.py"]


def test_in_scope_plain_directory_selects_files_under_it() -> None:
    assert paths_in_scope(["src"], PLAIN_DIRECTORY_PATHS) == ["src/a.py", "src/sub/b.py"]


def test_in_scope_plain_directory_with_trailing_slash_selects_files_under_it() -> None:
    assert paths_in_scope(["src/"], PLAIN_DIRECTORY_PATHS) == ["src/a.py", "src/sub/b.py"]
