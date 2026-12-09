"""Deliver lands after review. Close runs after the merge."""

from __future__ import annotations

import re
from pathlib import Path

from conftest import REPO_ROOT
from helpers import section_text

CLOSE = REPO_ROOT / "skills/close/SKILL.md"


def _flat(path: Path) -> str:
    return re.sub(r"\s+", " ", path.read_text(encoding="utf-8")).strip()


def test_deliver_lands_after_review() -> None:
    flat = " ".join(section_text("deliver").split())

    assert "independent reviewer" in flat
    assert "orchestra land --phase <phase-slug>" in flat
    assert flat.index("independent reviewer") < flat.index("orchestra land --phase <phase-slug>")


def test_close_runs_after_merge_from_the_primary_checkout() -> None:
    flat = _flat(CLOSE)

    assert "after the pull request merges" in flat
    assert "primary checkout" in flat
    assert "orchestra close --phase <phase-slug>" in flat
    assert flat.index("primary checkout") < flat.index("orchestra close --phase <phase-slug>")


def test_close_does_not_write_position() -> None:
    text = CLOSE.read_text(encoding="utf-8")

    assert "Do not write `score:position`" in text
    assert "canon create --type score:position" not in text
