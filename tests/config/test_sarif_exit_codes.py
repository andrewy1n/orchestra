from __future__ import annotations

from pathlib import Path

import pytest

from orchestra.config.project_config import ProjectConfigError, load_project_config

CHECK = '[verify.unit]\nrunner = ["pytest", "{tests}", "{report}"]\n[checks.c]\nkind = "static"\ncommand = "scan -o {sarif}"\nsarif = true\n'


def test_sarif_check_must_declare_ok_exit_codes(tmp_path: Path) -> None:
    (tmp_path / "orchestra.toml").write_text(CHECK, encoding="utf-8")
    with pytest.raises(ProjectConfigError, match="ok_exit_codes"):
        load_project_config(tmp_path)


def test_sarif_check_with_declared_ok_exit_codes_loads(tmp_path: Path) -> None:
    text = CHECK + "ok_exit_codes = [0, 1]\n"
    (tmp_path / "orchestra.toml").write_text(text, encoding="utf-8")
    assert load_project_config(tmp_path).checks["c"].ok_exit_codes == (0, 1)
