from __future__ import annotations

import re

from conftest import REPO_ROOT
from helpers import skill_text
from skill_extraction import extract_invocations

SKILL = REPO_ROOT / "skills" / "maintain" / "SKILL.md"


def _flat() -> str:
    return re.sub(r"\s+", " ", skill_text("maintain"))


def test_maintain_runs_only_when_the_user_starts_it() -> None:
    assert "disable-model-invocation: true" in SKILL.read_text().split("---")[1]


def test_maintain_records_yes_as_open_and_no_as_dismissed() -> None:
    creates = [
        invocation["payload"]
        for invocation in extract_invocations(SKILL.read_text())
        if invocation["subcommand"] == "create"
    ]
    assert [payload["status"] for payload in creates] == ["dismissed"]
    assert creates[0]["dismissed_reason"] == "wont-do"
    assert creates[0]["source"].startswith("maintain")
    text = _flat()
    assert "orchestra idea open" in text
    assert '--source "maintain, through PR <number>"' in text
    assert "--kind" not in text


def test_maintain_writes_only_ideas() -> None:
    invocations = extract_invocations(SKILL.read_text())
    assert {invocation["type"] for invocation in invocations if invocation["type"]} == {
        "composer:idea"
    }


def test_maintain_needs_a_case_for_harmful_now() -> None:
    text = _flat()
    assert "It needs a real case" in text
    assert "Without a case, use the next level" in text


def test_maintain_does_not_change_code() -> None:
    assert "Edit code, guards or exception lists from this skill" in _flat()
