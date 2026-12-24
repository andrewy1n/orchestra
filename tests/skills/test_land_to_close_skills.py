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

    assert "the review" in flat
    assert "lands a pull request" in flat
    assert flat.index("the review") < flat.index("lands a pull request")
    assert "orchestra land --phase" not in flat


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


def test_close_skill_and_brief_describe_outcome_contract() -> None:
    for text in (_flat(CLOSE), section_text("close")):
        for heading in ("Landed", "Deviations", "Provides", "Deferred", "Met exit criteria"):
            assert f"### {heading}" in text
        for tag in ("[plan]", "[code]", "[env]", "[scope]"):
            assert tag in text
        assert "- confirmed: <entry>" in text
        assert "- broken: <entry>" in text
