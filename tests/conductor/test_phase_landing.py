"""Landing leaves integration to the repo."""

from __future__ import annotations

import re

from conftest import REPO_ROOT
from helpers import section_text

MERGE_STEP = re.compile(
    r"merge that branch into `main`"
    r"|merge into `main`"
    r"|merge onto main"
    r"|merge `main`"
    r"|Landing merge"
    r"|git -C <primary-checkout> merge phase/<phase-slug>"
    r"|from primary checkout merge"
    r"|skip branch commit, merge, and store commit"
    r"|merge (?:the phase branch )?into the default branch",
    re.IGNORECASE,
)
PUSH_STEP = re.compile(
    r"\bgit push\b|\bpush only\b|\bpush appears\b|\bpush unless\b",
    re.IGNORECASE,
)
PULL_REQUEST_STEP = re.compile(
    r"\bgh pr\b|\bpull request\b|\bpull-request\b|\bopen a pr\b",
    re.IGNORECASE,
)
STORE_COMMIT_STEP = re.compile(
    r"commit the store|store commit|git -C <primary-checkout> add -- \.canon",
    re.IGNORECASE,
)
_NEGATION = re.compile(
    r"\b(?:do not|don't|never|must not|not to carry out|not carry out)\b"
    r"|\bno (?:push|merge|pull request|store commit)\b",
    re.IGNORECASE,
)
_CLAUSE_SPLIT = re.compile(r"\n+|(?<=[.;])\s+|\s+—\s+|\s+otherwise\s+", re.IGNORECASE)


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _blocks(text: str) -> list[str]:
    """Join wrapped lines; keep headings, bullets, and git commands apart."""
    blocks: list[str] = []
    buf: list[str] = []

    def flush() -> None:
        if buf:
            blocks.append(" ".join(buf))
            buf.clear()

    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            flush()
            continue
        if buf and (stripped.startswith(("-", "#")) or stripped.startswith("git ")):
            flush()
        buf.append(stripped)
    flush()
    if not blocks and text.strip():
        blocks.append(text.strip())
    return blocks


def affirmative_matches(text: str, pattern: re.Pattern[str]) -> list[str]:
    """Clauses that tell the agent to perform `pattern`, ignoring prohibitions."""
    found: list[str] = []
    for block in _blocks(text):
        for part in _CLAUSE_SPLIT.split(block):
            clause = part.strip()
            if not clause or _NEGATION.search(clause):
                continue
            if pattern.search(clause):
                found.append(_flat(clause))
    return found


def _landing_paragraph(text: str) -> str:
    flat = _flat(text)
    start = flat.find("The phase body includes a `## Landing` section")
    assert start != -1
    end = flat.find("for deliver.", start)
    assert end != -1
    return flat[start : end + len("for deliver.")]


def landing_surfaces() -> list[tuple[str, str]]:
    """Landing instructions: shared kinds and the workflow guide."""
    shared = section_text("kinds-and-focus")
    guide = (REPO_ROOT / "docs/workflow.md").read_text()
    return [
        ("orchestra/conductor/briefs/sections/kinds-and-focus.md", _landing_paragraph(shared)),
        ("docs/workflow.md", _landing_paragraph(guide)),
    ]


def test_r2_omits_default_branch_merge() -> None:
    """R2: Landing instructions do not merge the phase branch into the default branch."""
    for label, text in landing_surfaces():
        hits = affirmative_matches(text, MERGE_STEP)
        assert hits == [], (label, hits)


def test_r3_omits_push() -> None:
    """R3: Landing instructions contain no push step."""
    for label, text in landing_surfaces():
        hits = affirmative_matches(text, PUSH_STEP)
        assert hits == [], (label, hits)


def test_r4_omits_pull_request() -> None:
    """R4: Landing instructions contain no pull-request step."""
    for label, text in landing_surfaces():
        hits = affirmative_matches(text, PULL_REQUEST_STEP)
        assert hits == [], (label, hits)


def test_r7_omits_store_commit_on_default_branch() -> None:
    """R7: Landing instructions contain no store commit on the default branch."""
    for label, text in landing_surfaces():
        hits = affirmative_matches(text, STORE_COMMIT_STEP)
        assert hits == [], (label, hits)
