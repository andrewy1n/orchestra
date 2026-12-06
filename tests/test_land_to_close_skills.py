"""Verify ends at the gate and the proof packet. Land is its own phase-end step."""

from __future__ import annotations

import re
from pathlib import Path

from conftest import REPO_ROOT
from helpers import phase_end_text

DELIVER = REPO_ROOT / "skills/deliver/SKILL.md"
CLOSE = REPO_ROOT / "skills/close/SKILL.md"
PHASE_END = phase_end_text()


def _flat(path: Path) -> str:
    return re.sub(r"\s+", " ", path.read_text(encoding="utf-8")).strip()


def _land_section() -> str:
    text = PHASE_END
    start = text.find("\n## Land\n")
    if start == -1:
        return ""
    following = re.search(r"\n## (?!Land\n)", text[start + 1 :])
    end = start + 1 + following.start() if following else len(text)
    return re.sub(r"\s+", " ", text[start:end]).strip()


def test_deliver_lands_after_review() -> None:
    flat = _flat(DELIVER)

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


def test_land_is_separate_phase_end_step() -> None:
    phase_end = PHASE_END

    assert "\n## Land\n" in phase_end
    assert "## Commit the phase branch and stop" not in phase_end
    assert phase_end.find("\n## Proof packet\n") < phase_end.find("\n## Land\n")
    assert "orchestra land --phase <phase-slug>" in _flat(DELIVER)


def test_land_requires_landing_section() -> None:
    assert "Land runs only when the phase has a Landing section" in _land_section()


def test_land_requires_gate() -> None:
    section = _land_section()

    assert "Land runs only when the gate holds at the phase head" in section
    assert "proof packet exists at that head" in section


def test_land_commits_phase_branch() -> None:
    section = (
        _land_section()
        .lower()
        .replace("`orchestra land --phase <phase-slug>`", "orchestra land --phase <phase-slug>")
    )

    commit = "commit the phase branch from the phase worktree"
    assert commit in section
    assert "orchestra land --phase <phase-slug>" in section
    assert section.index(commit) < section.index("orchestra land --phase <phase-slug>")
