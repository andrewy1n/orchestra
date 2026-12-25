"""Executor mode stays derived and optional."""

from __future__ import annotations

import re

import helpers as h
from conftest import REPO_ROOT


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def test_executor_is_an_optional_override_and_approach_stays_optional():
    work_item = h.record_def("work-item")
    assert work_item["payload_enum"]["executor"] == ["inline", "subagent"]
    assert "executor" in work_item["payload"]
    assert "executor" in work_item["optional_payload"]
    assert "Approach" not in work_item["required_sections"]


def test_derived_wave_mode_and_explicit_overrides_use_one_executor():
    for path in (
        REPO_ROOT / "orchestra/conductor/briefs/sections/kinds-and-focus.md",
        REPO_ROOT / "docs/workflow.md",
    ):
        doc = _flat(path.read_text())
        assert "Dispatch derives" in doc
        assert "Every task in a wave uses the same executor." in doc
        assert "explicit" in doc.lower()
