"""Contract tests for the dismissal rules in triage-ideas and engage."""

from __future__ import annotations

import re

from helpers import skill_text

REASONS = ("duplicate", "done-elsewhere", "obsolete", "wont-do", "superseded")


def _flat(name: str) -> str:
    return re.sub(r"\s+", " ", skill_text(name))


def _assert_dismiss_rule(text: str) -> None:
    lower = text.lower()
    for reason in REASONS:
        assert reason in lower
    assert "dismissed_reason" in text
    assert "replaced_by" in text
    assert re.search(r"replaced_by[^.]{0,200}(duplicate|superseded)", text) or re.search(
        r"(duplicate|superseded)[^.]{0,200}replaced_by", text
    )
    for sentence in re.split(r"(?<=[.:;])\s+", lower):
        if "unrecorded" in sentence:
            assert re.search(r"\b(never|not|no)\b", sentence)


def test_triage_lists_ideas_without_derived_area():
    text = _flat("triage-ideas")
    assert "untriaged" in text
    assert "orchestra view roadmap" in text
    lower = text.lower()
    assert "derived area" in lower or "placement" in lower


def test_triage_lists_withdrawn_phase_ideas():
    text = _flat("triage-ideas")
    assert "phase withdrawn" in text
    assert "reopen" in text.lower()
    assert "dismiss" in text.lower()


def test_triage_dismiss_asks_reason_and_replaced_by():
    _assert_dismiss_rule(_flat("triage-ideas"))


def test_align_does_not_dismiss_ideas():
    assert "dismissed_reason" not in _flat("align")


def test_triage_places_the_effort_of_an_unplaced_idea():
    text = _flat("triage-ideas")
    assert "orchestra place" in text
    assert re.search(r"never set `area` on an idea that has an `effort`", text, re.I)


def test_init_promotes_with_the_command_that_clears_the_area():
    text = _flat("init")
    assert "orchestra idea promote" in text
    assert "clears the idea's own area" in text
    assert '"status":"promoted"' not in text.replace(" ", "")
