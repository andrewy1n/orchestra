"""Exercise the import-linter contracts in pyproject.toml.

The contracts are the boundary. This file does not keep a second allowed-import
table. It checks that lint-imports keeps the real tree and rejects a planted
upward import and a planted dashboard import of the status command.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ROOT_PACKAGES = ("orchestra", "dashboard", "installer")
_COPY_IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", "node_modules", ".pytest_cache")


def _copy_packages(destination: Path) -> None:
    for name in ROOT_PACKAGES:
        shutil.copytree(REPO_ROOT / name, destination / name, ignore=_COPY_IGNORE, symlinks=True)
    shutil.copy(REPO_ROOT / "pyproject.toml", destination / "pyproject.toml")


def _lint(root: Path) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(root)
    binary = Path(sys.executable).with_name("lint-imports")
    return subprocess.run(
        [str(binary), "--no-cache"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_lint_imports_keeps_the_tree() -> None:
    result = _lint(REPO_ROOT)
    assert result.returncode == 0, result.stdout + result.stderr


def test_lint_imports_rejects_an_upward_import(tmp_path: Path) -> None:
    _copy_packages(tmp_path)
    leak = tmp_path / "orchestra" / "canon" / "leak_probe.py"
    leak.write_text(
        "from orchestra.conductor.phases.workflow import workflow\n",
        encoding="utf-8",
    )
    result = _lint(tmp_path)
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "Orchestra package layers BROKEN" in output
    assert "orchestra.canon.leak_probe -> orchestra.conductor.phases.workflow.workflow" in output


def test_lint_imports_rejects_dashboard_importing_the_status_command(tmp_path: Path) -> None:
    _copy_packages(tmp_path)
    leak = tmp_path / "dashboard" / "backend" / "leak_probe.py"
    leak.write_text("import orchestra.views.status\n", encoding="utf-8")
    result = _lint(tmp_path)
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert "Dashboard does not import" in output
    assert "BROKEN" in output
    assert "dashboard.backend.leak_probe -> orchestra.views.status" in output
