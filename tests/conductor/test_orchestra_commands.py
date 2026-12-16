"""Skills name orchestra commands, not the retired aff commands."""

from __future__ import annotations

import re
from pathlib import Path

from conftest import REPO_ROOT
from helpers import section_text

SKILLS = REPO_ROOT / "skills"
DELIVER = SKILLS / "deliver" / "SKILL.md"

# Command tokens, including a line break between the words and `bin/aff check`.
# `aff check-run` names the record, not the command. `aff verdict` stays.
_AFF_CHECK = re.compile(r"(?<![\w.-])aff\s+check\b(?!-)")
_AFF_CLOSE = re.compile(r"(?<![\w.-])aff\s+close-batch\b")


def command_violations(text: str) -> list[str]:
    """aff commands a skill still tells the agent to run."""
    found: list[str] = []
    if _AFF_CHECK.search(text):
        found.append("aff check")
    if _AFF_CLOSE.search(text):
        found.append("aff close-batch")
    return found


def scan_skills(skills_root: Path) -> list[str]:
    violations: list[str] = []
    for path in sorted(skills_root.rglob("*.md")):
        for item in command_violations(path.read_text()):
            violations.append(f"{path.relative_to(skills_root)}: tells the agent to run {item}")
    return violations


def test_fixture_old_aff_commands_fail_and_record_names_do_not():
    bad = "Run `aff check --acceptance <id>` then `aff close-batch`.\n"
    assert command_violations(bad) == ["aff check", "aff close-batch"]
    wrapped = "if needed so `aff\n      check` can run.\nbin/aff close-batch\n"
    assert command_violations(wrapped) == ["aff check", "aff close-batch"]
    ok = (
        "Captures aff check-run evidence.\n"
        "Run `orchestra check` and `orchestra close-batch`.\n"
        "orchestra check --acceptance <id>\n"
        "aff verdict --cwd <repo-or-worktree> --at <revision> <claim-id>\n"
        "`aff` is the verdict command on PATH.\n"
    )
    assert command_violations(ok) == []


def test_skills_name_no_aff_commands_and_deliver_lands():
    violations = scan_skills(SKILLS)
    assert not violations, "\n".join(violations)
    deliver_skill = DELIVER.read_text()
    assert "orchestra deliver run" in deliver_skill
    assert "orchestra deliver start" in deliver_skill
    assert "orchestra deliver poll" in deliver_skill
    assert "orchestra deliver run" in section_text("deliver")
    assert "orchestra land --phase" not in section_text("deliver")
