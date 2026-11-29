from __future__ import annotations

from pathlib import Path

import pytest
from canon_support import make_project, seed_effort
from interfaces.interfaces_support import invoke

from orchestra.canon.project import open_store


@pytest.fixture
def root(tmp_path: Path) -> Path:
    seed_effort(make_project(tmp_path), "payments", "stripe")
    return tmp_path


def _declare(root: Path, *lines: str) -> None:
    project = open_store(root)
    phase = project.resolve("score:phase", "stripe")
    body = f"{str(phase.get('body', '')).rstrip()}\n\n## Protected paths\n\n" + "\n".join(lines)
    project.update(phase["id"], body=body + "\n")


def test_prints_declared_patterns_one_per_line(root: Path) -> None:
    _declare(root, "config/app.toml", ".claude/hooks/**")
    result = invoke("orchestra", ["declared-paths", "stripe"], root)
    assert result.code == 0, result.err
    assert result.out.splitlines() == ["config/app.toml", ".claude/hooks/**"]


def test_prints_nothing_when_nothing_is_declared(root: Path) -> None:
    result = invoke("orchestra", ["declared-paths", "stripe"], root)
    assert result.code == 0, result.err
    assert result.out == ""


def test_drops_broad_declarations(root: Path) -> None:
    _declare(root, "**", ".claude/**", "tests/**", "config/app.toml")
    result = invoke("orchestra", ["declared-paths", "stripe"], root)
    assert result.out.splitlines() == ["config/app.toml"]


@pytest.mark.parametrize(
    "guard_path",
    [
        ".claude/gate-protected-paths.txt",
        ".claude/hooks/gate_file_guard.py",
        ".claude/settings.json",
        "orchestra/conductor/verification/review/path_match.py",
        ".githooks/pre-commit",
    ],
)
def test_drops_guard_owned_paths(root: Path, guard_path: str) -> None:
    _declare(root, guard_path, "config/app.toml")
    result = invoke("orchestra", ["declared-paths", "stripe"], root)
    assert result.out.splitlines() == ["config/app.toml"]


def test_unknown_phase_fails_with_message(root: Path) -> None:
    result = invoke("orchestra", ["declared-paths", "missing"], root)
    assert result.code != 0
    assert "missing" in result.err
