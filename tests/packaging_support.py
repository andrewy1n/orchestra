"""Build Python packages from isolated copies of the checkout."""

from __future__ import annotations

import shutil
from pathlib import Path


def copy_build_inputs(root: Path, destination: Path) -> None:
    for name in ("pyproject.toml", "README.md"):
        shutil.copy2(root / name, destination / name)
    for name in ("orchestra", "dashboard", "installer", "scripts"):
        shutil.copytree(
            root / name,
            destination / name,
            symlinks=True,
            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info", "node_modules"),
        )
