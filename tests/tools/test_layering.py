"""Tools is listed as a setuptools package.

Its place at the bottom of the import graph is the layers contract in pyproject.toml.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]


def test_pyproject_lists_tools_package() -> None:
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    packages: list[str] = data["tool"]["setuptools"]["packages"]
    assert "orchestra.tools" in packages
