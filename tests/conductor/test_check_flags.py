from __future__ import annotations

from pathlib import Path

import pytest
from test_levels_cli import _run

from orchestra.tools import Git


def _project(root: Path) -> None:
    Git(root).run("init", "-q")
    (root / "orchestra.toml").write_text(
        '[verify.unit]\nrunner = ["pytest", "{tests}", "{report}"]\n[checks.lint]\nkind = "static"\ncommand = "touch ran"\n',
        encoding="utf-8",
    )


@pytest.mark.parametrize("flag", ["--revision", "--base", "--phase", "--store"])
def test_single_check_refuses_a_flag_it_would_ignore(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], flag: str
) -> None:
    _project(tmp_path)
    code, _, err = _run(
        ["levels", "run", "--cwd", str(tmp_path), "--check", "lint", flag, "x"], capsys
    )
    assert code == 2
    assert flag in err
    assert not (tmp_path / "ran").exists()


def test_single_check_runs_without_those_flags(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _project(tmp_path)
    code, doc, _ = _run(["levels", "run", "--cwd", str(tmp_path), "--check", "lint"], capsys)
    assert (code, doc["ok"]) == (0, True)
