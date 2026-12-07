from __future__ import annotations

from pathlib import Path

SUITE_DIR = Path(".suite")


def ignore_run_files(root: Path) -> None:
    """Keep run output out of git status, so that land accepts the tree."""
    suite = root / SUITE_DIR
    suite.mkdir(parents=True, exist_ok=True)
    marker = suite / ".gitignore"
    if not marker.exists():
        marker.write_text("*\n", encoding="utf-8")
