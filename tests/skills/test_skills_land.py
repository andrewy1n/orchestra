"""Shared docs integrate the phase branch with `orchestra land`, not by hand."""

from __future__ import annotations

import re

from conftest import REPO_ROOT
from helpers import section_text

HAND_INTEGRATION = (
    "as the repo's own contributor instructions describe",
    "contributor instructions do not say how a finished branch lands",
    "gh pr merge",
)


def _flat(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def test_landing_section_has_no_merge_or_suite_command() -> None:
    shared = _flat(section_text("kinds-and-focus"))
    for flat in (shared, _flat((REPO_ROOT / "docs/workflow.md").read_text())):
        assert "`merge: <command>`" not in flat
        assert "`suite: <command>`" not in flat
        assert "replaces `phase_gate.suite.command`" not in flat
        for phrase in HAND_INTEGRATION:
            assert phrase not in flat
    assert "names branch, worktree, base and repo only" in shared
    assert "`orchestra.toml` `[land]` configures the adapter" in shared
