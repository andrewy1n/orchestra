"""Shared docs name the same Landing section."""

from __future__ import annotations

import re

from conftest import REPO_ROOT
from helpers import section_text

from tests.conductor.test_phase_landing import (
    MERGE_STEP,
    PUSH_STEP,
    STORE_COMMIT_STEP,
    affirmative_matches,
)

KEEP = (
    "branch `phase/<phase-slug>`",
    "worktree `<repo>/.worktrees/<phase-slug>`",
    "base `main`",
)


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def _landing_paragraph(text: str) -> str:
    flat = _flat(text)
    start = flat.find("The phase body includes a `## Landing` section")
    assert start != -1
    end = flat.find("for deliver.", start)
    assert end != -1
    return flat[start : end + len("for deliver.")]


def test_shared_docs_name_the_same_landing():
    phrases = (
        *KEEP,
        "Incidental work has no Landing section.",
        "A phase body that omits Landing is not ready",
        "for deliver.",
    )
    for name, text in (
        ("kinds-and-focus.md", section_text("kinds-and-focus")),
        ("docs/workflow.md", (REPO_ROOT / "docs/workflow.md").read_text()),
    ):
        doc = _landing_paragraph(text)
        for phrase in phrases:
            assert phrase in doc, name
        assert affirmative_matches(doc, MERGE_STEP) == [], name
        assert affirmative_matches(doc, PUSH_STEP) == [], name
        assert affirmative_matches(doc, STORE_COMMIT_STEP) == [], name
